# Raspberry Pi SD Wi-Fi network root image

Pi 3B・3B+・4B・5B 向けの独立した候補イメージ生成処理。既存の有線PXEイメージroleは変更しない。
Ansibleは指定したARM64 builder上でdracut、FAT組立て、最終圧縮と再読込検査を実行する。
実SDへの書込、DHCP変更、既存rootfs変更、再起動は行わない。

## 生成

builderにはPython 3.14、dracut、cpio、kmod、gzip、xz、mtools、util-linuxが必要。
対象と同じARM64 userspaceを実行できるLinux hostを使う。
各機種の `sysroot` は同じカーネル世代の**ビルド用** NFS root を読み取り専用でマウントする。
`dracut --sysroot` は対象の `usr/lib/dracut/dracut-functions.sh` を読み込む。実機が DHCP で選ぶ軽量な稼働用 root は kernel/modules マーカーの照合に使う。すべての入力 sysroot を組み立て前に検査する。
Pi4のkernel、modules、DTB、start4/fixup4、Wi-Fi firmwareを同じreleaseから準備し、
sysrootはread-onlyでmountする。sysroot内にはPython 3.14、wpa_supplicant、wpa_cli、iw、
systemd-networkd/networkctl、mount.nfs4が必要。networkctlのDHCP JSONはsystemd 261形式を使う。

### Pi 3B・3B+・4B・5B を同じイメージで起動する

共通モードは各世代の読み取り専用 sysroot、対応する kernel release、起動ファイルをまとめて指定する。
次の指定と下記の共通の work / output / image ID / source revision を組み合わせる。

```yaml
rpi_sd_wifi_model: universal
rpi_sd_wifi_model_inputs:
  pi3: {sysroot: /srv/pi34/root-ro, tftp_dir: /srv/pi3/boot, kernel_release: 6.18.71-v8+}
  pi4: {sysroot: /srv/pi34/root-ro, tftp_dir: /srv/pi4/boot, kernel_release: 6.18.71-v8+}
  pi5: {sysroot: /srv/pi5/root-ro, tftp_dir: /srv/pi5/boot, kernel_release: 6.18.36-v8-homecluster+}
```

ファームウェアが機種別ディレクトリから kernel、initramfs、cmdline を選ぶ。
initramfs は Device Tree の compatible、実行中のカーネル、カードの PARTUUID を照合する。
3 世代とも Wi-Fi の鍵交換には wpa_supplicant を使う。機体の Wi-Fi MAC を DHCP と NFSv4 の機体識別に使う。
対応する NFS root に各 `rootfs-kernel-bundle-pi{3,4,5}.json` を `/usr/lib/sd-netboot/kernel-bundle.json` として配置する。

書き込み後、全機種で使える 2.4 GHz の AP を `wifi.conf` に設定する。
任意の `wifi-5g.conf` を設定すると、3B+・4B・5B はそちらを選ぶ。接続先の選択は起動時に一度行う。
どちらも空で初回起動すれば機種と無線 MAC を SD に記録できる。

### 機種別イメージ

Pi 3B・3B+ の共通カードは `rpi_sd_wifi_model: pi3` を指定する（既定は `pi4`）。
同世代の `kernel8.img`、`bootcode.bin`、`start.elf`、`fixup.dat`、両方の BCM2710 DTB と
各機種の BCM43430 / BCM43455 無線 firmware を使う。配布直後の空の `wifi.conf` で最初に
起動すると、`diagnostics/boot-status.txt` に `board` と `wifi_mac` を残し、設定待ち
（`config_empty_value`）で止まる。登録後にカードへ Wi-Fi 設定を書き、3B は 2.4 GHz を選ぶ。

Pi 5 Model B は `rpi_sd_wifi_model: pi5` を指定する。対象のカーネルを `kernel8.img` として
渡し、同じビルドの BCM2712 DTB と modules、ファームウェアの
`overlays/bcm2712d0.dtbo` と `overlays/overlay_map.dtb` を揃える。配布版は
BCM43455 の SDIO firmware・NVRAM・CLM を含む。空のカードで最初に起動すると、
Pi 3 と同じ手順で `board=5B` と無線 MAC を採取できる。Pi 5 Model B 以外の BCM2712
機種は対象外。Wi-Fi NFS 起動試験にはこのカーネルに対応した rootfs を用意する。

独立したinventoryに`rpi_sd_image_builders`を定義し、`become`できる接続先を指定する。
実inventoryや認証情報はこのrepositoryへ追加しない。

```yaml
# build-vars.yml: 例示path。実際のmount・保存先へ置き換える。
rpi_sd_wifi_build_enabled: true
rpi_sd_wifi_sysroot: /srv/sd-build/pi4-source-ro
rpi_sd_wifi_tftp_dir: /srv/sd-build/pi4-boot-assets-ro
rpi_sd_wifi_work_root: /srv/sd-build
rpi_sd_wifi_output_root: /srv/sd-artifacts
rpi_sd_wifi_image_id: pi4-wifi-candidate-001
rpi_sd_wifi_kernel_release: 6.18.56-v8+
rpi_sd_wifi_source_revision: REPLACE_WITH_REVIEWED_40_HEX_COMMIT
```

```sh
ansible-playbook -i /path/to/build-inventory.yml \
  ansible/openwrt/playbooks/build-rpi-sd-wifi-image.yml \
  -e @/path/to/build-vars.yml
```

指定commitのpayloadだけを`git archive`で転送する。新しいimage IDと空のwork/outputを必要とし、
同じIDへ上書きしない。remote jobはAnsible asyncで動き、操作端末の切断後もbuilderに残る。
切断時は既存async jobと`artifacts/<image-id>/result.json`を確認し、同じbuildを再投入しない。
source/、runs/、artifacts/はbuilderの永続diskへ置く。

生成物は`<output-root>/<image-id>/`の次のfile。

- `<image-id>.img.xz`: 512 MiBのMBR/FAT32イメージを`xz -9e -T1`で圧縮。
- `manifest.json`: source revision、kernel/modules hash、partition ID、boot file hash。
- `result.json`: compressed/raw size・SHA-256、生成結果。実機受入は別判定。
- `rootfs-kernel-bundle.json`: 対応する専用rootfsへ配置するmarker。
- `SHA256SUMS`: 配布fileのchecksum。詳細な生成ログは`build.log`。

```sh
cd /path/to/artifacts/IMAGE_ID
sha256sum -c SHA256SUMS
xz --test IMAGE_ID.img.xz
xz -dc IMAGE_ID.img.xz | sha256sum
# 最後の値をresult.jsonのraw_sha256と照合する。
```

生成時にはFAT内の全manifest対象fileを再読込し、checksum、partition、空credentialを照合する。
圧縮後も展開streamのsize/hashを未圧縮イメージと比較する。
SDを焼く前に、専用端末のMAC・AP・対応rootfsとserver設定を準備する。

## Wi-Fiとserver側の前提

FAT直下の`wifi.conf`だけを編集する。passwordをGit・会話・診断へ貼らない。

```ini
country=JP
ssid=YOUR_SSID
password=YOUR_PASSWORD
```

WPA2-Personal/CCMP、単一SSID、IPv4が初回対象。`=`以降はそのままの値で、引用符は不要。
SSIDはUTF-8の1〜32 byte、passwordは印字可能ASCIIの8〜63文字。
BOM付きUTF-8・LF・CRLFを受け付け、重複key、未知key、制御文字、空credentialは拒否する。
実credentialと導出PSKはRAM内だけでsupplicantへ渡す。FATのwifi.conf自体は平文なのでSDを管理する。

Wi-Fi MACに対してDHCPで以下を返す。未登録端末や欠落値からdefault rootfsを起動しない。

- Option 17: `192.0.2.10:/exports/pi4-fixed/nfs`のような固定NFSv4 root-path。
- Option 224: `overlay_id=pi4-fixture,roles=base,desktop,stage=stg`。
  `stage=stg`と`overlay_id`を必須とし、同一boot内でroleを固定する。

専用rootfsはNFSv4.2でread-only exportし、`/usr/lib/modules/<exact-release>/`を用意する。
同じkernel/module集合を使うことをserver側で検証してから、生成されたmarkerを
`/usr/lib/sd-netboot/kernel-bundle.json`へ配置する。markerを置くだけでは別kernelとの互換性は成立しない。
rootfsはsystemd、overlay root、保持したnetworkdと共存するように準備する。
NetworkManagerにはboot MACを管理対象外にする設定を渡す。用途は`/etc/sd-netboot-role`で受け取る。
k3s/desktopの自動provisioning、データ永続化、DHCP設定のapplyは本roleに含まない。

`rpi_sd_wifi_handshake` の既定は `auto`。Pi 4 の接続比較で `userspace` を選ぶと、
`cmdline.txt` に `brcmfmac.feature_disable=0x2000` を追加する。これは 6.18 系の
brcmfmac でファームウェアの supplicant を無効にする指定。WPA2-PSK/CCMP の接続条件は共通。

## 診断と受入

`boot-trace.json` の `requested_country` は `iw reg set` に渡した国コード。
無線検出時と接続待ち終了時に、取得できた `global_country`、対象 PHY 固有の
`phy_country`、ドライバーの `psk_handshake_offload_advertised` も記録する。
共通規制ドメインだけを返す機器では `phy_country` は省略される。

FATの`diagnostics/boot-status.txt`と`boot-events.jsonl`へ、boot ID、段階、固定reason、
Wi-Fi MACを保存する。前回bootも含め128 KiB未満へ制限し、SSID/password/PSKは含めない。
MACを事前取得できない場合も同じSDで確認・登録できる。
電源停止後に `diagnostics/boot-trace.json` も回収する。各処理の開始・終了・失敗を
起動後のミリ秒で追える。Wi-Fi 接続待ちでは supplicant の状態、接続・切断・一時無効化などの
イベント名、通知された理由やステータスコードを保存する。`monitor=attached` が購読開始を示す。
SSID、一時鍵、生の制御メッセージは記録しない。Wi-Fi の反復イベントは RAM でまとめ、
約10秒ごとと処理終了時に FAT へ保存する。詳細は1起動あたり最大6 KiBで、
前回の起動には `previous-` が付く。
HTTP診断受信口、boot file更新bundle、Pi5、データ用iSCSIは後続対応。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 scripts/ansible/test_sd_wifi_image.py
# mtoolsを備えた環境ではFATの実書込・再読込検証も実行する。
```

source fixture・ARM64 binary/chroot検査・完成イメージ検査を通しても、Pi4のSDIO、firmware、
実AP認証、lease更新、NFS維持、shutdown、k3s/desktopの実機受入を代替しない。
物理検証は必要なserver設定と候補版が揃ってからまとめて行う。

### Pi 4B で PSCI を試す共通カード

ARM64 builder で [TF-A の Pi 4B 修正](https://github.com/TrustedFirmware-A/trusted-firmware-a/commit/e290b85b6ffd9af10b1e0df606cb2516109384aa) を含む revision を固定し、TF-A の checkout で BL31 を生成する。

```sh
LC_ALL=C make -j3 PLAT=rpi4 CROSS_COMPILE="$(gcc -dumpmachine)-" DEBUG=0 bl31
sha256sum build/rpi4/release/bl31.bin
git rev-parse HEAD
```

共通生成の `rpi_sd_wifi_model_inputs.pi4.trusted_firmware` に `path`（builder 上の BL31 の絶対パス）、`sha256`、`revision`（TF-A の完全なコミット ID）を指定する。生成時に armstub ヘッダーと SHA-256 を照合し、Pi 4 の設定に `enable_gic=1` と `armstub=pi4/bl31.bin` を追加する。オプションを省略すると従来の起動方式になる。カーネルと NFS root の世代は従来どおり照合する。実機では起動中の DT の PSCI と CPU の停止・復帰を確認する。二段起動には別途 kexec 対応の第1カーネルが必要。

Pi 4 の PSCI 構成では、TF-A が DTB を展開する 1 MiB を 128 MiB の位置に確保し、initramfs を 256 MiB の位置にロードする。GPU firmware の自動配置では DTB と initramfs が隣接し得る。同じ TF-A の DT 更新処理で initramfs の gzip ヘッダーまで書き換わるケースを確認した。
