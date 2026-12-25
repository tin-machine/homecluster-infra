# 端末別の動画フィルター

管理用 playbook の任意タグ `family_video_filter` で、指定したブリッジの DHCP 予約1件に適用する。
`openwrt_family_dns_school_ips` の単一 IPv4、`openwrt_family_video_reservation` の UCI セクション名、
`openwrt_family_video_interface` の直接接続経路が一致することが起動条件。既存端末の TCP/UDP 443 を
双方向で処理するため、対象経路のフローオフロードを使っていないことを確認する。

- nDPI 5.0 が接続開始時に取得した YouTube 関連ホスト名を端末・接続先 IP・プロトコル・端末側ポートに対応付ける。
  nftables が通信の続く接続の有効期限を更新する。既定では `openwrt_family_dns_block_start_hour` から翌6時（日本時間）に転送を遮断する。
- ペアが一致した平文 DNS の応答から `googlevideo.com` 配下の A レコードを TTL の範囲（最大1時間）で登録する。
  学習するリゾルバーは管理機の AdGuard Home と、任意の `openwrt_family_video_additional_resolvers`。
  他の名前の応答にも出現したアドレスには IP 単位の遮断を適用しない。判別できた接続のホスト名を優先する。
- ローカルの `/tmp/family-video/events.jsonl` に対象端末の UDP/TCP 53 の質問、応答、DNS サーバー、
  応答コード・アドレスと集合更新、識別できた動画接続を記録する。UTC 時刻、管理者専用、1 MiB × 2世代。
  再起動で消える。生パケットは保存しない。AdGuard Home を使った問い合わせの DNS 遮断理由は従来の Query Log で確認する。
- 対象はルーティングされる IPv4。ECH・トンネル・暗号化 DNS、開始時を捕捉できなかった接続など、ホスト名や DNS 応答を
  観測できない経路は識別できない場合がある。TCP DNS の途中からの観測、不完全な断片も収集対象外。
  Classroom に埋め込まれた YouTube 動画は動画制限の対象になる。

稼働確認と解除は対象機で行う。

```sh
/etc/init.d/family-video status
nft list table inet family_video
tail -n 15 /tmp/family-video/events.jsonl
/etc/init.d/family-video disable
/etc/init.d/family-video stop
```

最後の2行で自動起動と稼働中のフィルターを解除する。再適用する場合は同じタグ・変数を使用する。
実機と同じパッケージでの模擬試験には `tests/test_video_filter.py` を使う。QUIC の試験は管理端末で
`python3 tests/make_quic_fixture.py`（aioquic）を実行し、出力を試験用コピーの
`tests/synthetic-quic.json` に保存してから行う。試験は合成パケットをメモリ内で処理する。

## 毎日複数の時間帯を設定する場合

`openwrt_family_dns_daily_policy.windows` に日本時間の `HH:MM-HH:MM` のリストを指定する。
開始分を含み終了分を含まない。日付をまたぐ区間を1つ含める。
`services` は各端末で使うサービス ID から DNS サフィックスのリストへの辞書。
学校用端末は `openwrt_family_dns_school_services` で指定し、既定値は YouTube と TikTok。
AdGuard Home のサービス一覧を元に用意し、定義の変更時に更新する。
ワイルドカードは左端ラベルのみ対応する。

AdGuard Home の端末別ルールは夜間に有効で、対象サフィックスを全時間帯で
ループバック上の dnsdist に転送する。dnsdist での遮断は NXDOMAIN 応答として記録される。
動画フィルターも使用中なら `family_dns,family_video_filter` の両タグで反映する。

`openwrt_family_dns_daily_policy.extra_domains` に追加の DNS サフィックスを列挙すると、
学校用端末とサービス指定の各端末に同じ時間帯で適用する。広告専用端末には適用しない。
`openwrt_family_dns_scheduled_domains` は従来どおり学校用端末だけに適用する。

LAN アドレスの割り当て前に AdGuard Home が再試行を使い切る場合は、
`openwrt_family_dns_recover_on_lan_up` を有効にする。LAN 接続の7秒後に接続状態を確認し、
自動起動が有効で停止中の場合だけ再起動する。
