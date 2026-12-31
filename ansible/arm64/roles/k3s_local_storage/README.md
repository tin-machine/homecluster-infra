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
