#!/usr/bin/env python3
"""Executable contracts for the isolated Pi4 SD image, without live systems."""
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
FILES=ROOT/'ansible/openwrt/roles/rpi_sd_wifi_image/files'
sys.path.insert(0,str(FILES))
import boot
import build_image
import build_universal
import boot_trace
import wifi_config


class ConfigTests(unittest.TestCase):
    def test_literal_encoding_and_boundaries(self):
        ssid=' 日本語#= '
        secret=' #="$(id)\\ '
        data=('country=JP\nssid='+ssid+'\npassword='+secret+'\n').encode()
        parsed=wifi_config.parse_wifi_config(b'\xef\xbb\xbf'+data.replace(b'\n',b'\r\n'))
        self.assertEqual(parsed['ssid'],ssid)
        self.assertEqual(parsed['password'],secret)
        output=wifi_config.supplicant_config(parsed)
        self.assertNotIn(secret,output)
        self.assertIn('ssid='+ssid.encode().hex(),output)

    def test_psk_golden_vector(self):
        config={'country':'US','ssid':'IEEE','password':'password'}
        self.assertIn('psk=f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e',wifi_config.supplicant_config(config))

    def test_invalid_input_never_echoed(self):
        baseline=b'country=JP\nssid=example\npassword=private-fixture-password\n'
        variants=[baseline+b'password=duplicate',baseline+b'unknown=secret-value',
                  baseline.replace(b'example',b''),baseline.replace(b'JP',b'ZZ'),
                  baseline.replace(b'example',b'x'*33),baseline.replace(b'example',b'x\x00y'),
                  baseline.replace(b'example',b'x\ry'),baseline.replace(b'example',b'x\x7fy'),
                  baseline.replace(b'example',b'\xff'),baseline.replace(b'example','x\u0085y'.encode()),
                  b'#'*4097,b'country=JP\nssid=example\n',baseline.replace(b'private-fixture-password',b'p'*64)]
        for data in variants:
            with self.subTest(length=len(data)):
                with self.assertRaises(wifi_config.ConfigError) as error:
                    wifi_config.parse_wifi_config(data)
                self.assertNotIn('private-fixture-password',str(error.exception))
                self.assertNotIn('secret-value',str(error.exception))

    def test_cli_is_secret_free_and_writes_private_file(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory);(p/'wifi.conf').write_text('country=JP\nssid=example\npassword=private-fixture-password\n')
            result=subprocess.run([sys.executable,str(FILES/'wifi_config.py'),str(p/'wifi.conf'),'--supplicant-output',str(p/'wpa.conf')],capture_output=True,text=True)
            self.assertEqual(result.returncode,0)
            self.assertEqual(json.loads(result.stdout),{'ok':True})
            self.assertNotIn('private-fixture-password',result.stdout+result.stderr)
            self.assertEqual((p/'wpa.conf').stat().st_mode&0o777,0o600)


def lease(root='192.0.2.10:/gentoo/fixed-rpi4/nfs',role='overlay_id=fixture,roles=base,k3s_stg_agent,stage=stg'):
    return {'options':[{'tag':17,'data':list(root.encode())},{'tag':224,'data':list(role.encode())}]}


class LeaseTests(unittest.TestCase):
    def test_raw_networkctl_schema_and_role_list(self):
        selected=boot.select_root(lease())
        self.assertEqual(selected['roles'],'base,k3s_stg_agent')
        self.assertEqual(selected['path'],'/gentoo/fixed-rpi4/nfs')

    def test_base64_schema(self):
        value=lease()
        for option in value['options']:
            option['data']=base64.b64encode(bytes(option['data'])).decode()
        self.assertEqual(boot.select_root(value)['stage'],'stg')

    def test_networkctl_hex_schema(self):
        value=lease()
        for option in value['options']:
            option['data']=bytes(option['data']).hex()
        self.assertEqual(boot.select_root(value)['roles'],'base,k3s_stg_agent')

    def test_fail_closed_on_missing_duplicate_bad_or_production(self):
        variants=[{'options':[]},{'Options':[]},lease(root='192.0.2.10:/gentoo/../nfs'),
                  lease(root='192.0.2.10:/gentoo/latest/nfs'),lease(root='$(id):/nfs'),
                  lease(role='overlay_id=fixture,role=desktop,stage=prod'),
                  lease(role='overlay_id=fixture,role=a,roles=b,c,stage=stg'),
                  lease(role='overlay_id=fixture,roles=a,stage=stg,command=id')]
        duplicated=lease();duplicated['options'].append(duplicated['options'][0]);variants.append(duplicated)
        for value in variants:
            with self.subTest(value=value):
                with self.assertRaises(boot.BootError):
                    boot.select_root(value)


class UniversalImageTests(unittest.TestCase):
    def setUp(self):
        self.profile = dict(kernel_release='test+', kernel_sha256='a'*64, modules_sha256='b'*64,
                            boot_protocol_version=1)
        self.header = dict(schema_version=2, model='universal', image_id='test', partuuid='11111111-01',
                           models={model: dict(self.profile) for model in build_image.BOOT_FILES})

    def select(self, model, compatible, **overrides):
        args = dict(header=self.header, partuuid='11111111-01', model_args=[model],
                    compatible=compatible, kernel_release='test+')
        return boot.select_boot_manifest(**dict(args, **overrides))

    def test_all_boards_and_profiles(self):
        boards = [('pi3','3-model-b','3B'), ('pi3','3-model-b-plus','3B+'),
                  ('pi4','4-model-b','4B'), ('pi5','5-model-b','5B')]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for model, compatible, expected in boards:
                with self.subTest(board=expected):
                    profile, board = self.select(model, ('raspberrypi,'+compatible).encode()+b'\x00brcm,soc\x00')
                    self.assertEqual((profile['model'], profile['universal'], board), (model, True, expected))
                    preferred = root / 'wifi-5g.conf'
                    preferred.write_bytes(build_image.EMPTY_WIFI)
                    self.assertEqual(boot.wifi_profile_path(root, board, True), root / 'wifi.conf')
                    preferred.write_bytes(b'country=JP\nssid=lab\npassword=test-only\n')
                    self.assertEqual(boot.wifi_profile_path(root, board, True),
                                     root / 'wifi.conf' if board=='3B' else preferred)

    def test_wrong_payload_never_selects_a_root(self):
        compatible = b'raspberrypi,4-model-b'
        for overrides in [{'model_args':[]}, {'model_args':['pi4','pi4']}, {'partuuid':'other'},
                          {'model_args':['pi3']}, {'kernel_release':'other'},
                          {'header':dict(self.header, models={})},
                          {'header':dict(self.header, schema_version=1)}]:
            with self.subTest(overrides=overrides), self.assertRaises(boot.BootError):
                self.select('pi4', compatible, **overrides)
        del self.header['models']['pi4']['modules_sha256']
        with self.assertRaises(boot.BootError):
            self.select('pi4', compatible)

    def test_shared_firmware_requires_identical_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'
            dest = Path(directory) / 'boot/overlay_map.dtb'
            source.write_bytes(b'a')
            build_universal.install_firmware(source, dest)
            build_universal.install_firmware(source, dest)
            source.write_bytes(b'b')
            with self.assertRaisesRegex(ValueError, 'conflicting_shared_firmware'):
                build_universal.install_firmware(source, dest)

    def test_pi4_psci_is_scoped_and_requires_the_expected_firmware(self):
        normal = build_universal.config_text()
        config = build_universal.config_text(pi4_psci=True)
        before, tail = normal.split('[pi4]\n')
        _, after = tail.split('[pi5]\n')
        self.assertTrue(config.startswith(before + '[pi4]\n'))
        self.assertTrue(config.endswith('[pi5]\n' + after))
        section = config.split('[pi4]\n')[1].split('[pi5]\n')[0].splitlines()
        self.assertIn('armstub=pi4/bl31.bin', section)
        self.assertIn('enable_gic=1', section)
        values = dict(line.split('=', 1) for line in section if '=' in line)
        start = int(values['device_tree_address'], 0)
        end = int(values['device_tree_end'], 0)
        initrd, = [line.split() for line in section if line.startswith('initramfs ')]
        self.assertEqual(initrd[:2], ['initramfs', 'pi4/initramfs.img'])
        self.assertEqual(end - start, 1 << 20)
        self.assertGreaterEqual(int(initrd[2], 0), end)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'bl31.bin'
            target = Path(directory) / 'boot/pi4/bl31.bin'
            binary = bytearray(8192)
            struct.pack_into('<I', binary, 0xf0, 0x5afe570b)
            source.write_bytes(binary)
            spec = dict(path=str(source), sha256=hashlib.sha256(binary).hexdigest(), revision='a' * 40)
            metadata = build_universal.install_pi4_bl31(spec, target)
            self.assertEqual(target.read_bytes(), binary)
            self.assertEqual(metadata['sha256'], spec['sha256'])
            with self.assertRaisesRegex(ValueError, 'digest_mismatch'):
                build_universal.install_pi4_bl31(dict(spec, sha256='0' * 64), target)
            source.write_bytes(bytes(8192))
            with self.assertRaisesRegex(ValueError, 'armstub_header'):
                build_universal.install_pi4_bl31(spec, target)

    def test_runtime_root_rejected_before_building_any_model(self):
        with tempfile.TemporaryDirectory() as directory:
            roots = {m: Path(directory) / m for m in build_image.BOOT_FILES}
            inputs = {}
            for model, root in roots.items():
                script = root / 'usr/lib/dracut/dracut-functions.sh'
                script.parent.mkdir(parents=True)
                if model != 'pi5':
                    script.write_text('# builder input\n')
                inputs[model] = dict(sysroot=str(root), tftp_dir=str(root), kernel_release='6.18')
            with self.assertRaisesRegex(ValueError, 'pi5: build sysroot missing .*dracut-functions'):
                build_universal.model_sources(inputs)
            (roots['pi5'] / 'usr/lib/dracut/dracut-functions.sh').write_text('# builder input\n')
            self.assertEqual(set(build_universal.model_sources(inputs)), set(roots))

    def test_model_filters_select_matching_files(self):
        config = build_universal.config_text()
        for model in build_image.BOOT_FILES:
            section = config.split(f'[{model}]\n', 1)[1].split('[', 1)[0]
            self.assertIn(f'kernel={model}/kernel8.img\n', section)
            self.assertIn(f'initramfs {model}/initramfs.img followkernel\n', section)
            self.assertIn(f'cmdline={model}/cmdline.txt\n', section)
            self.assertEqual('device_tree=' in section, model=='pi5')


class BootContracts(unittest.TestCase):
    def test_root_mounts_cannot_pin_nfs_in_daemon_state_namespace(self):
        self.assertNotIn(boot.STATE,boot.LOWER.parents)
        self.assertNotIn(boot.STATE,boot.BOOT.parents)
        self.assertNotIn(boot.STATE,boot.OVERLAY.parents)
        with patch.object(boot,'atomic_write') as writer,patch.object(boot,'run'):
            boot.pin_mount(boot.LOWER,'192.0.2.10:/fixture','nfs4','ro,hard')
        self.assertIn('IgnoreOnIsolate=yes',writer.call_args.args[1])
        self.assertIn('DefaultDependencies=no',writer.call_args.args[1])

    def test_kernel_bundle_mismatch_is_rejected(self):
        expected={'kernel_release':'fixture','kernel_sha256':'a'*64,'modules_sha256':'b'*64,'boot_protocol_version':1}
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);p=root/'usr/lib/sd-netboot/kernel-bundle.json';p.parent.mkdir(parents=True)
            p.write_text(json.dumps(expected));(root/'usr/lib/modules/fixture').mkdir(parents=True)
            boot.verify_root(root,expected)
            p.write_text(json.dumps({**expected,'modules_sha256':'c'*64}))
            with self.assertRaisesRegex(boot.BootError,'kernel_bundle_mismatch'):
                boot.verify_root(root,expected)

    def test_diagnostics_rotates_and_stays_bounded(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(os,'sync'),contextlib.redirect_stdout(io.StringIO()):
            p=Path(directory)
            first=boot.Diagnostics(p,'fixture','11111111-1111-1111-1111-111111111111')
            first.set_network('wlan0','02:00:00:00:00:01')
            first.event('config_valid')
            self.assertIn('wifi_mac=02:00:00:00:00:01',(p/'boot-status.txt').read_text())
            with self.assertRaises(boot.BootError):
                first.set_network('wlan0','private-fixture-password')
            second=boot.Diagnostics(p,'fixture','22222222-2222-2222-2222-222222222222')
            for _ in range(280):
                second.event('wifi_associated')
            self.assertIn(first.boot_id,(p/'previous-boot-status.txt').read_text())
            self.assertLess(sum(x.stat().st_size for x in p.iterdir()),128*1024)
            self.assertIn(second.boot_id,(p/'boot-status.txt').read_text())
            with self.assertRaises(boot.BootError):
                second.event('wifi_associated',reason='arbitrary_password')

    def test_trace_captures_control_events_and_states_without_identifiers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            control = root/'wpa'/'wlan0'
            control.parent.mkdir()
            trace = boot_trace.BootTrace(root, 'fixture', 'boot-fixture')
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as daemon:
                daemon.bind(str(control))
                daemon.settimeout(1)
                with trace.step('wifi_association'), boot_trace.AssociationMonitor(control, trace) as monitor:
                    command, peer = daemon.recvfrom(256)
                    self.assertEqual(command, b'ATTACH')
                    for message in [
                        b'OK\n',
                        b'<3>CTRL-EVENT-DISCONNECTED bssid=00:11:22:33:44:55 reason=15 locally_generated=1',
                        b'<3>CTRL-EVENT-SSID-TEMP-DISABLED id=0 ssid="private-network" duration=10 reason=WRONG_KEY',
                        b'<3>CTRL-EVENT-AUTH-REJECT status_code=17',
                        b'<3>CTRL-EVENT-IGNORE password=private-password',
                    ]:
                        daemon.sendto(message, peer)
                    self.assertFalse(monitor.status(['ssid=private-network', 'wpa_state=4WAY_HANDSHAKE']))
                    self.assertTrue(monitor.status(['wpa_state=COMPLETED']))
            text = (root/'boot-trace.json').read_text()
            events = json.loads(text)['events']
            self.assertIn('WRONG_KEY', text)
            self.assertIn('4WAY_HANDSHAKE', text)
            self.assertIn('COMPLETED', text)
            self.assertTrue(any(e.get('reason') == 15 and e.get('locally_generated') == 1 for e in events))
            self.assertTrue(any(e.get('status_code') == 17 for e in events))
            for private in ('private-network', 'private-password', '00:11:22:33:44:55'):
                self.assertNotIn(private, text)
            self.assertFalse(monitor.local.exists())

    @unittest.skipUnless(shutil.which('wpa_cli'), 'wpa_cli required for control socket test')
    def test_status_reply_uses_the_shared_state_mount(self):
        with tempfile.TemporaryDirectory() as directory, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as daemon:
            state = Path(directory)
            control = state/'wpa'
            control.mkdir()
            daemon.bind(str(control/'wlan0'))
            daemon.settimeout(2)
            observed = []

            def respond():
                request, peer = daemon.recvfrom(256)
                observed.append((request, Path(peer).parent))
                daemon.sendto(b'wpa_state=COMPLETED\n', peer)

            thread = threading.Thread(target=respond)
            thread.start()
            try:
                with patch.object(boot, 'STATE', state):
                    self.assertIn('wpa_state=COMPLETED', boot.supplicant_status('wlan0'))
            finally:
                thread.join(3)
            self.assertEqual(observed, [(b'STATUS', state)])

    def test_only_requested_radio_and_global_country_are_recorded(self):
        reg = ('global\ncountry JP: DFS-JP\nphy#20 (self-managed)\ncountry US: DFS-FCC\n'
               'phy#2 (self-managed)\ncountry 00: DFS-UNSET\n')
        self.assertEqual(boot_trace.regulatory_countries(reg, '2'),
                         {'global_country': 'JP', 'phy_country': '00'})
        self.assertEqual(boot_trace.regulatory_countries(reg, '5'), {'global_country': 'JP'})
        self.assertEqual(boot_trace.regulatory_countries('global\ncountry private: x', '2'), {})

    def test_radio_trace_tolerates_missing_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            trace = boot_trace.BootTrace(Path(directory), 'fixture', 'boot-fixture')
            with patch.object(Path, 'read_text', return_value='0'), patch.object(boot, 'run', side_effect=[
                SimpleNamespace(returncode=0, stdout='global\ncountry JP: DFS-JP'),
                SimpleNamespace(returncode=0, stdout='Wiphy phy0\nSupported extended features:'),
            ]):
                boot.record_radio_state(trace, 'wlan0', 'device_ready')
            self.assertIs(trace.document['events'][-1]['psk_handshake_offload_advertised'], False)
            self.assertEqual(trace.document['events'][-1]['global_country'], 'JP')
            with patch.object(Path, 'read_text', side_effect=FileNotFoundError()):
                boot.record_radio_state(trace, 'wlan0', 'association_end')
            self.assertEqual(set(trace.document['events'][-1]), {'radio_check', 'ms'})

    def test_missing_monitor_preserves_timeout_and_trace_rotates(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(os, 'sync'), contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            diag = boot.Diagnostics(root, 'fixture', '11111111-1111-1111-1111-111111111111')
            diag.event('sd_detected')
            with self.assertRaisesRegex(boot.BootError, 'wifi_association_timeout'):
                with diag.trace.step('wifi_association'), boot_trace.AssociationMonitor(root/'wpa'/'wlan0', diag.trace) as monitor:
                    self.assertFalse(monitor.status([]))
                    for _ in range(400):
                        diag.trace.record(event='DISCONNECTED', reason=15)
                    raise boot.BootError('wifi_association_timeout')
            saved = diag.trace.path.read_bytes()
            self.assertLessEqual(len(saved), boot_trace.TRACE_LIMIT)
            self.assertIn(b'unavailable', saved)
            self.assertIn(b'failed', saved)
            next_boot = boot.Diagnostics(root, 'fixture', '22222222-2222-2222-2222-222222222222')
            next_boot.event('sd_detected')
            with next_boot.trace.step('dhcp_options'):
                pass
            self.assertEqual((root/'previous-boot-trace.json').read_bytes(), saved)
            self.assertNotIn(b'DISCONNECTED', next_boot.trace.path.read_bytes())
            resumed = boot_trace.BootTrace(root, 'fixture', next_boot.boot_id)
            self.assertEqual(resumed.document, next_boot.trace.document)

    def test_diagnostic_io_failure_is_not_boot_success(self):
        with tempfile.TemporaryDirectory() as directory,contextlib.redirect_stdout(io.StringIO()):
            p=Path(directory)/'not-directory';p.touch()
            d=boot.Diagnostics(p,'fixture','11111111-1111-1111-1111-111111111111')
            d.event('root_selected','fail','root_or_role_missing')
            self.assertTrue(d.io_failed)

    def test_daemons_have_ram_lifetime_flags_and_shared_units(self):
        for name in ['sd-netboot-wpa.service','sd-netboot-networkd.service']:
            value=(FILES/'units'/name).read_text()
            for line in ['DefaultDependencies=no','IgnoreOnIsolate=yes','RefuseManualStop=yes','SurviveFinalKillSignal=yes','RootDirectory=/run/sd-netboot-runtime']:
                self.assertIn(line,value)
        self.assertIn('systemd-networkd.service', (FILES/'boot.py').read_text())

    def test_exitrd_never_releases_network_with_nfs_or_unreadable_mounts(self):
        guard=(FILES/'shutdown-network.sh').read_text().split('# Only this image')[0]
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'mountinfo'
            for content,expected in [(None,False),('1 2 0:1 / /oldroot ro - nfs4 server:/root ro\n',False),
                                     ('1 2 0:1 / /oldroot ro - nfs server:/root ro\n',False),
                                     ('1 2 0:1 / /oldroot ro - tmpfs tmpfs rw\n',True)]:
                if content is not None:
                    p.write_text(content)
                script='check() {\n'+guard.replace('/proc/self/mountinfo',str(p))+'\necho RELEASE_ALLOWED\n}\ncheck\n'
                result=subprocess.run(['/bin/sh','-c',script],capture_output=True,text=True)
                self.assertEqual(result.returncode,0)
                self.assertEqual('RELEASE_ALLOWED' in result.stdout,expected)


class ArtifactTests(unittest.TestCase):

    def test_userspace_handshake_changes_only_one_boot_argument(self):
        normal = build_image.boot_cmdline('12345678-01', 'auto')
        userspace = build_image.boot_cmdline('12345678-01', 'userspace')
        self.assertEqual(normal.count('\n'), 1)
        self.assertIn('sd_netboot.partuuid=12345678-01', normal)
        self.assertNotIn('feature_disable=', normal)
        self.assertEqual(userspace, normal.rstrip('\n') + ' brcmfmac.feature_disable=0x2000\n')

    def test_pi3_boot_files_and_both_board_firmware(self):
        self.assertEqual(set(build_image.BOOT_FILES['pi3']), {
            'bootcode.bin', 'fixup.dat', 'start.elf', 'bcm2710-rpi-3-b.dtb',
            'bcm2710-rpi-3-b-plus.dtb',
        })
        for compat, chip, model in [
            ('3-model-b', '43430', '3B'), ('3-model-b-plus', '43455', '3B+'),
        ]:
            self.assertEqual(boot.detect_board('pi3', f'raspberrypi,{compat}\0brcm,bcm2837\0'.encode()), model)
            self.assertIn(f'brcmfmac{chip}-sdio.raspberrypi,{compat}', build_image.WIFI_FIRMWARE['pi3'])
        with self.assertRaisesRegex(boot.BootError, 'boot_manifest_mismatch'):
            boot.detect_board('pi3', b'raspberrypi,4-model-b\0')

    def test_pi5_model_b_boot_assets_and_radio(self):
        self.assertEqual(set(build_image.BOOT_FILES['pi5']), {
            'bcm2712-rpi-5-b.dtb', 'overlays/bcm2712d0.dtbo', 'overlays/overlay_map.dtb',
        })
        self.assertEqual(build_image.WIFI_FIRMWARE['pi5'], ('brcmfmac43455-sdio',))
        self.assertEqual(boot.detect_board('pi5', b'raspberrypi,5-model-b\0brcm,bcm2712\0'), '5B')
        with self.assertRaisesRegex(boot.BootError, 'boot_manifest_mismatch'):
            boot.detect_board('pi5', b'raspberrypi,5-compute-module\0brcm,bcm2712\0')

    def test_factory_cards_record_radio_before_rejecting_empty_credentials(self):
        for model, board, interface in [('pi3', '3B', 'wlan0'), ('pi5', '5B', 'wld0')]:
            with self.subTest(model=model):
                self.check_factory_radio(model, board, interface)

    def check_factory_radio(self, model, board, interface):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            card = root / 'wifi.conf'
            card.write_bytes(build_image.EMPTY_WIFI)
            diag = boot.Diagnostics(root / 'diagnostics', model + '-fixture')
            diag.context['board'] = board
            def found_radio(record):
                record.set_network(interface, '02:00:00:00:00:03')
            with patch.object(boot, 'identify_radio', side_effect=found_radio), patch.object(boot, 'run') as called:
                with self.assertRaises(wifi_config.ConfigError) as error:
                    boot.read_wifi_settings(card, model, diag)
                self.assertEqual(error.exception.reason, 'config_empty_value')
                called.assert_called_once_with(['modprobe', 'brcmfmac'])
            status = (root / 'diagnostics/boot-status.txt').read_text()
            self.assertIn(f'board={board}\n', status)
            self.assertIn(f'interface={interface}\n', status)
            self.assertIn('wifi_mac=02:00:00:00:00:03\n', status)
            with patch.object(boot, 'run') as called:
                with self.assertRaises(wifi_config.ConfigError):
                    boot.read_wifi_settings(card, 'pi4', diag)
                called.assert_not_called()

    def test_dracut_requests_cypress_provider_for_pi4_wifi(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            sysroot = work / 'sysroot'
            (sysroot / 'usr/lib/python3.14').mkdir(parents=True)
            args = SimpleNamespace(sysroot=sysroot, kernel_release='fixture')

            def check_command(argv):
                if argv[0] == 'dracut':
                    drivers = argv[argv.index('--add-drivers') + 1].split()
                    self.assertIn('brcmfmac', drivers)
                    self.assertIn('brcmfmac-cyw', drivers)
                    raise StopIteration

            with patch.object(build_image, 'command', side_effect=check_command):
                with self.assertRaises(StopIteration):
                    build_image.build_initrd(args, work, {})

    def test_nfs_transport_names_have_site_independent_databases(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory);build_image.write_network_databases(p)
            self.assertIn('tcp 6 TCP',(p/'protocols').read_text())
            self.assertIn('tcp tpi_cots_ord v inet tcp - -',(p/'netconfig').read_text())

    def test_all_concatenated_dracut_archives_are_extracted(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory);a=p/'a';b=p/'b';a.mkdir();b.mkdir()
            (a/'module.ko.xz').write_bytes(b'module')
            (b/'init').write_bytes(b'userspace')
            build_image.newc_write(a,p/'a.cpio');build_image.newc_write(b,p/'b.cpio')
            first=(p/'a.cpio').read_bytes()
            image=p/'combined.cpio';image.write_bytes(first+(p/'b.cpio').read_bytes())
            self.assertEqual(build_image.cpio_archive_offsets(image),[0,len(first)])
            image.write_bytes(first+b'invalid')
            with self.assertRaises(ValueError):
                build_image.cpio_archive_offsets(image)

    def test_dracut_zero_exit_does_not_hide_missing_module(self):
        build_image.assert_dracut_log_ok(b'dracut[I]: including base\n')
        for data in [b'dracut[E]: FAILED: module install',b"dracut-install: Failed to find module 'fixture'"]:
            with self.assertRaisesRegex(ValueError,'dracut_reported_error'):
                build_image.assert_dracut_log_ok(data)

    def test_newc_preserves_only_dev_special_files(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory);root=p/'root';(root/'dev').mkdir(parents=True)
            node=root/'dev/null';node.touch()
            original=Path.lstat
            special=SimpleNamespace(st_mode=0o020666,st_rdev=os.makedev(1,3))
            def lstat(path):
                return special if path==node else original(path)
            with patch.object(Path,'lstat',lstat):
                build_image.newc_write(root,p/'initrd.cpio')
            value=(p/'initrd.cpio').read_bytes();offset=value.index(b'dev/null\0')-110
            header=value[offset:offset+110]
            self.assertEqual(int(header[6+8:6+16],16),0o020666)
            self.assertEqual(int(header[6+9*8:6+10*8],16),1)
            self.assertEqual(int(header[6+10*8:6+11*8],16),3)

    def test_vendor_plus_kernel_reaches_readonly_source_guard(self):
        argv=['builder','--sysroot','/source','--tftp-dir','/assets','--work-dir','/work/new',
              '--output-dir','/output/new','--image-id','fixture','--kernel-release','6.18.56-v8+',
              '--source-revision','a'*40]
        with patch.object(sys,'argv',argv),patch.object(build_image,'source_is_readonly',side_effect=RuntimeError('readonly_boundary_reached')):
            with self.assertRaisesRegex(RuntimeError,'readonly_boundary_reached'):
                build_image.main()

    def test_mbr_is_bootable_and_partuuid_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            image=Path(directory)/'test.img';build_image.mbr(image,256,0x12345678)
            with image.open('rb') as f: value=f.read(512)
            self.assertEqual(value[510:],b'\x55\xaa')
            self.assertEqual(struct.unpack_from('<I',value,440)[0],0x12345678)
            entry=struct.unpack('<B3sB3sII',value[446:462])
            self.assertEqual((entry[0],entry[2],entry[4],entry[5]),(0x80,0x0c,2048,256*2048-2048))
            with self.assertRaises(FileExistsError):
                build_image.mbr(image,256,0x12345678)

    def test_fat_roundtrip_and_empty_credentials(self):
        if not shutil.which('mformat') or not shutil.which('mcopy'):
            self.skipTest('mtools integration runs on the ARM64 builder')
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory);build_image.LOG=p/'build.log'
            image=p/'test.img';build_image.mbr(image,256,0x12345678)
            build_image.command(['mformat','-i',str(image)+'@@1048576','-F','-T',str(256*2048-2048),'-v','RPI_NETBOOT','::'])
            (p/'wifi.conf').write_bytes(build_image.EMPTY_WIFI)
            manifest={'files':{}}
            (p/'boot-manifest.json').write_text(json.dumps(manifest))
            for name in ['wifi.conf','boot-manifest.json']:
                build_image.command(['mcopy','-i',str(image)+'@@1048576',p/name,'::/'])
            build_image.verify_image(image,p,manifest)
            (p/'wifi.conf').write_text('password=must-not-be-distributed\n')
            build_image.command(['mcopy','-o','-i',str(image)+'@@1048576',p/'wifi.conf','::/'])
            with self.assertRaisesRegex(ValueError,'image_credentials_not_empty'):
                build_image.verify_image(image,p,manifest)


if __name__=='__main__':
    unittest.main()
