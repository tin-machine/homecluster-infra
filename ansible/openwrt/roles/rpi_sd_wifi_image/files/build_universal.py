#!/usr/bin/env python3
"""Assemble a single FAT boot partition from three independently verified ARM64 bundles."""
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import re
import time
from types import SimpleNamespace

import build_image as build


WIFI_FILES = ('wifi.conf', 'wifi-5g.conf')
MARKER_FIELDS = ('boot_protocol_version', 'kernel_release', 'kernel_sha256', 'modules_sha256')


def model_sources(inputs):
    if not isinstance(inputs, dict) or set(inputs) != set(build.BOOT_FILES):
        raise ValueError('three_model_inputs_required')
    sources = {}
    for model in build.BOOT_FILES:
        values = inputs[model]
        required = {'sysroot', 'tftp_dir', 'kernel_release'}
        optional = {'trusted_firmware'} if model == 'pi4' else set()
        if not isinstance(values, dict) or not required <= values.keys() <= required | optional:
            raise ValueError('invalid_model_input_fields')
        if not build.KERNEL.fullmatch(values['kernel_release']):
            raise ValueError('invalid_kernel_release')
        paths = [Path(values[key]) for key in ('sysroot', 'tftp_dir')]
        if not all(path.is_absolute() and path.is_dir() for path in paths):
            raise ValueError('absolute_source_directories_required')
        build.check_dracut_sysroot(paths[0], model)
        sources[model] = SimpleNamespace(model=model, sysroot=paths[0].resolve(),
                                         tftp_dir=paths[1].resolve(), kernel_release=values['kernel_release'])
        if 'trusted_firmware' in values:
            sources[model].trusted_firmware = values['trusted_firmware']
    return sources


def install_firmware(source, destination):
    if destination.exists():
        if build.digest(source) != build.digest(destination):
            raise ValueError('conflicting_shared_firmware:' + destination.name)
    else:
        build.copy_plain(source, destination)


def install_pi4_bl31(spec, destination):
    if not isinstance(spec, dict) or set(spec) != {'path', 'sha256', 'revision'}:
        raise ValueError('invalid_pi4_bl31_spec')
    if not all(isinstance(v, str) for v in spec.values()):
        raise ValueError('invalid_pi4_bl31_spec')
    source = Path(spec['path'])
    if (not source.is_absolute() or not source.is_file()
            or not re.fullmatch('[0-9a-f]{64}', spec['sha256'])
            or not re.fullmatch('[0-9a-f]{40}', spec['revision'])):
        raise ValueError('invalid_pi4_bl31_spec')
    binary = source.read_bytes()
    # VideoCore fills in the DTB and kernel addresses at boot.
    if len(binary) <= 4096 or binary[0xf0:0x100] != bytes.fromhex('0b57fe5a' + '00' * 12):
        raise ValueError('invalid_pi4_armstub_header')
    if hashlib.sha256(binary).hexdigest() != spec['sha256']:
        raise ValueError('pi4_bl31_digest_mismatch')
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(binary)
    return {'revision': spec['revision'], 'sha256': spec['sha256'], 'file': 'pi4/bl31.bin'}


def config_text(pi4_psci=False):
    lines = ['[all]', 'arm_64bit=1', 'enable_uart=1']
    for model in build.BOOT_FILES:
        lines.extend([f'[{model}]', f'kernel={model}/kernel8.img'])
        if model == 'pi4' and pi4_psci:
            # BL31 grows the firmware DT in place before starting Linux.
            lines.extend(['enable_gic=1', 'armstub=pi4/bl31.bin',
                          'device_tree_address=0x08000000', 'device_tree_end=0x08100000'])
            initrd_address = '0x10000000'
        else:
            initrd_address = 'followkernel'
        lines.extend([f'initramfs {model}/initramfs.img {initrd_address}', f'cmdline={model}/cmdline.txt'])
        if model == 'pi5':
            lines.extend(['device_tree=bcm2712-rpi-5-b.dtb', 'dtparam=pciex1'])
    return '\n'.join([*lines, '[all]', ''])


def assemble(args, sources):
    boot = args.work_dir / 'boot'
    boot.mkdir()
    signature = int(hashlib.sha256(args.image_id.encode()).hexdigest()[:8], 16) or 1
    partuuid = f'{signature:08x}-01'
    manifest = {'schema_version': 2, 'model': 'universal', 'image_id': args.image_id,
                'source_revision': args.source_revision, 'partuuid': partuuid, 'models': {}}
    for model, src in sources.items():
        assets = list(build.BOOT_FILES[model])
        for shared in build.BOOT_FILES['pi5'][1:]:
            if shared not in assets and (src.tftp_dir / shared).exists():
                assets.append(shared)
        for name in assets:
            install_firmware(src.tftp_dir / name, boot / name)
        work = args.work_dir / model
        work.mkdir()
        src.image_id = args.image_id
        src.source_revision = args.source_revision
        src.wifi_handshake = 'userspace'
        payload, initrd = build.build_kernel_payload(src, work)
        bundle = {key: payload[key] for key in MARKER_FIELDS}
        marker = args.output_dir / f'rootfs-kernel-bundle-{model}.json'
        marker.write_text(json.dumps(bundle, indent=2) + '\n')
        manifest['models'][model] = dict(bundle, wifi_handshake=src.wifi_handshake,
                                         initramfs_unpacked_bytes=payload['initramfs_unpacked_bytes'])
        build.copy_plain(src.tftp_dir / 'kernel8.img', boot / model / 'kernel8.img')
        build.copy_plain(initrd, boot / model / 'initramfs.img')
        cmdline = build.boot_cmdline(partuuid, src.wifi_handshake).rstrip()
        (boot / model / 'cmdline.txt').write_text(f'{cmdline} sd_netboot.model={model}\n')
    pi4_psci = hasattr(sources['pi4'], 'trusted_firmware')
    if pi4_psci:
        manifest['models']['pi4']['trusted_firmware'] = install_pi4_bl31(
            sources['pi4'].trusted_firmware, boot / 'pi4/bl31.bin')
    (boot / 'config.txt').write_text(config_text(pi4_psci))
    for name in WIFI_FILES:
        (boot / name).write_bytes(build.EMPTY_WIFI)
    (boot / 'diagnostics').mkdir()
    (boot / 'README.txt').write_text(
        'Wi-Fi NFS root for Raspberry Pi 3B, 3B+, 4B and 5B.\n'
        'After flashing, edit wifi.conf for the common network (2.4 GHz for 3B).\n'
        'Optional: fill wifi-5g.conf to select a different AP on 3B+, 4B and 5B.\n'
        'Use one WPA2-Personal/CCMP profile per file. Enter literal values without quotes.\n'
        'Register the hardware Wi-Fi MAC on the DHCP server for options 17 and 224.\n'
        'An empty profile records the board and Wi-Fi MAC in diagnostics/boot-status.txt.\n')
    manifest['files'] = {str(p.relative_to(boot)): build.digest(p) for p in sorted(boot.rglob('*'))
                         if p.is_file() and p.name not in WIFI_FILES}
    serialized = json.dumps(manifest, indent=2) + '\n'
    (boot / 'boot-manifest.json').write_text(serialized)
    (args.output_dir / 'manifest.json').write_text(serialized)
    return boot, manifest, signature


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-inputs', type=json.loads, required=True)
    for name in ('work-dir', 'output-dir'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--image-id', required=True)
    parser.add_argument('--source-revision', required=True)
    parser.add_argument('--size-mib', type=int, default=512)
    args = parser.parse_args()
    if not build.ID.fullmatch(args.image_id) or not re.fullmatch('[0-9a-f]{40}', args.source_revision):
        parser.error('invalid build identity')
    if not 256 <= args.size_mib <= 4096:
        parser.error('invalid image size')
    sources = model_sources(args.model_inputs)
    for root in {src.sysroot for src in sources.values()}:
        build.source_is_readonly(root)
    destinations = (args.work_dir, args.output_dir)
    if not all(path.is_absolute() and not path.exists() for path in destinations):
        parser.error('work and output must be new absolute paths')
    args.work_dir, args.output_dir = (path.resolve() for path in destinations)
    if args.work_dir.is_relative_to(args.output_dir) or args.output_dir.is_relative_to(args.work_dir):
        parser.error('work and output must be separate')
    for dest in (args.work_dir, args.output_dir):
        for src in sources.values():
            if any(dest.is_relative_to(path) for path in (src.sysroot, src.tftp_dir)):
                parser.error('work and output must be separate from inputs')
    args.work_dir.parent.mkdir(parents=True, exist_ok=True)
    with (args.work_dir.parent / '.sd-netboot-build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        args.work_dir.mkdir(mode=0o700)
        args.output_dir.mkdir(parents=True, mode=0o700)
        build.LOG = args.output_dir / 'build.log'
        started = time.monotonic()
        try:
            boot, manifest, signature = assemble(args, sources)
            build.write_release(args, boot, manifest, signature, started, WIFI_FILES)
        except Exception as error:
            failure = {'status': 'fail', 'reason': type(error).__name__, 'detail': str(error)[:200]}
            (args.output_dir / 'result.json').write_text(json.dumps(failure) + '\n')
            raise


if __name__ == '__main__':
    main()
