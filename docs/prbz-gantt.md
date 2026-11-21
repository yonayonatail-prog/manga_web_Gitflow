# プリビズ制作進行表

まだDrive同期フォルダの走査は行われていません。

```powershell
python tools/prbz_manager.py prepare --manifest examples/prbz-panels.json --root "<Drive同期フォルダ>/作品名/prbz依頼"
python tools/prbz_manager.py scan --root "<Drive同期フォルダ>/作品名/prbz依頼" --output docs/prbz-gantt.md
```

予定日をmanifestに設定するとMermaidガントが生成されます。実ファイル到着状況は表に出ます。
