# stg の USB-SSD に host swap を置く

SD または有線 PXE から起動する agent の inventory に次を指定する。Wi-Fi 用の SD では、起動後に `k3s_stg_storage` が `k3s_stg_agent` より先に実行される rootfs が必要。

```yaml
k3s_local_storage_enabled: true
k3s_local_storage_device: /dev/disk/by-id/usb-Example_SSD_SERIAL-0:0-part1
k3s_local_storage_filesystem_type: ext4
k3s_local_storage_usb_swap_enabled: true
k3s_local_storage_allow_format: false
k3s_local_storage_force_format: false
k3s_local_storage_ephemeral_agent_data: false
```

- 初回の空ディスクには GPT と第 1 パーティションを作る。既定はデータ用 10240 MiB と swap 用 2048 MiB の合計で、ext4 の管理領域もこの中に含む。既存の ext4 は容量を維持する。用途未確認の署名やパーティションがあれば停止する。
- 既存の USB ディスク上で有効な swapfile、または同じディスクの swap パーティションを優先する。標準パスの `local-swap/swapfile` が停止中ならそのまま有効化する。新しく必要な場合だけ ext4 上に 0600 のファイルを全量確保し、`mkswap` 後に priority 10 で有効化する。zram との併用に対応する。
- 起動ごとの storage play で再確認する。SSD が未接続のときは storage が失敗する。agent の起動にはデータ領域の mount と登録したデバイスの一致が必要。
- 既存ノードを移すときは先に `findmnt --mountpoint /var/lib/rancher/k3s` と `swapon --show` を調べ、従来の swap サービスと起動責任を一つにする。Pod の swap 利用は kubelet の `memorySwap.swapBehavior` で別に設定する。

## SD / Wi-Fi 起動時に接続中の USB ディスクを自動選択する

この起動方式を有効にした stg agent は、SD の PARTUUID と FAT の実マウントを照合し、起動ディスクを除外する。USB リーダーの SD も除外対象になる。残りの USB ディスクが 1 台なら手動登録は不要。別用途の USB ストレージは同時に接続しない。

**選択したディスクは初期化対象となる。** 既存の ext4 データ領域に管理用 swapfile がある場合、または既存 swap パーティションと使える ext4 がある場合はそのまま使う。新規の場合は GPT と 12 GiB の ext4 を作成し、2 GiB を host swap に割り当てる。複数候補や使用中の別マウントを検出した場合は停止する。

Wi-Fi rootfs に `wifi-usb-storage-pull` と `homecluster-wifi-storage.service` を配置し、検証済み infra revision の bare Git を `/usr/share/homecluster/stg-infra.git` に同梱する。起動時に DHCP の役割を `/run/dhcp/role.env` に渡し、`ansible-pull` がその固定 revision の `k3s-wifi-agent-storage.yml` を実行する。k3s はこの unit の成功とマウントに依存させる。SSH は独立して起動する。選択結果は `/run/homecluster-wifi-storage.json` に残る。

### Wi-Fi agent の iSCSI と USB キャッシュの併用

配布 rootfs の `/etc/homecluster/wifi-iscsi.json` で対象 agent を指定する。`node` は DHCP で照合する機体名、`lun_device` はその機体専用 LUN の iSCSI by-path、`lun_uuid` はその ext4 の UUID、`usb_optional` は SSD なし運転を許す場合だけ `true` とする。データ領域は起動前に用意し、`.homecluster/wifi-agent-owner` に機体名を保存する。storage unit を iSCSI mount unit に依存させ、k3s を storage unit に依存させる。

起動 SD 以外の USB ディスクがあれば、`/var/lib/homecluster-usb` にマウントして、その `agent/containerd` を iSCSI 上の同名ディレクトリに bind mount する。swapfile も USB に置く。USB なしを許す機体は iSCSI 側の containerd を使い、必要なイメージを再取得する。接続済みの USB ストレージが認識途中のときや LUN 照合に失敗したときは起動を止める。接続の変更はノードを停止してから行う。参加資格情報の配布と既存データの移行は機体別の起動設定で扱う。
