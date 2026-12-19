# claude-model-fallback-alert

Get a local warning when Claude Code records a model fallback, so you know which model is handling the rest of your work. No account, package install, or network connection is needed by the hook.

Users have [reported a switch that was easy to miss](https://github.com/anthropics/claude-code/issues/73485) and [a fallback persisting into later turns](https://github.com/anthropics/claude-code/issues/76964). If you use Claude for authorized reverse engineering or device work (bootloaders, root, firmware), the alert can help distinguish a recorded model change from a change in answer quality. Those reports do not establish how often particular tasks cause a switch.

## Requirements

- Claude Code with command hooks and readable local JSONL transcripts.
- Python 3.8+ on Windows, macOS, or Linux. Standard library only.

## Install or update

1. From a copy of this repository, install the script into your personal hooks directory:

   **macOS/Linux**
   ```sh
   mkdir -p "$HOME/.claude/hooks"
   cp model_fallback_alert.py "$HOME/.claude/hooks/"
   ```

   **Windows (PowerShell)**
   ```powershell
   New-Item -ItemType Directory -Force "$HOME/.claude/hooks" | Out-Null
   Copy-Item -LiteralPath .\model_fallback_alert.py -Destination "$HOME/.claude/hooks/"
   ```

2. Edit `~/.claude/settings.json` (Windows: `$HOME/.claude/settings.json`). For a new file, use the JSON below. If you already have settings, keep them: add a missing event key or **append the new entry to each existing event array**. Do not paste a second top-level `hooks` object or replace your other hooks.

   ```json
   {
     "hooks": {
       "UserPromptSubmit": [
         {"hooks": [{"type": "command", "command": "python3 \"$HOME/.claude/hooks/model_fallback_alert.py\""}]}
       ],
       "PostToolUse": [
         {"matcher": "*", "hooks": [{"type": "command", "command": "python3 \"$HOME/.claude/hooks/model_fallback_alert.py\""}]}
       ]
     }
   }
   ```

   On **Windows**, replace **both** command values with the following JSON string, filling in your profile path:
   ```json
   "py -3 \"C:/Users/YOU/.claude/hooks/model_fallback_alert.py\""
   ```
   If the launcher is not available to Claude Code, replace each inner hook object (the one with `type`) with this PowerShell form. Fill in the two actual paths; the initial `&` tells PowerShell to run the quoted executable.
   ```json
   {"type": "command", "shell": "powershell", "command": "& \"C:/Program Files/Python/Python312/python.exe\" \"C:/Users/YOU/.claude/hooks/model_fallback_alert.py\""}
   ```

3. Open Claude Code, run `/hooks`, and check both entries. Updates require copying only the new script; do not append the configuration a second time. To check your local Python installation without triggering a fallback, run `python3 model_fallback_alert.py --help` (Windows: `py -3` instead of `python3`).

## Stop or uninstall

Remove only the two settings entries you added. The copied script and its isolated state directory, `~/.claude/hook_state/model-fallback-alert/`, can then be removed. Leave your transcripts and other hooks alone.

## How it works

The hook runs when you submit a prompt or after a tool succeeds. By default it reports an explicit `model_refusal_fallback` record, not a change it infers from the quality of a reply. First use checks the last 4 MiB of the current transcript; subsequent calls read from the saved byte offset. A per-session lock keeps simultaneous callbacks from each issuing the same alert. After one alert for a session, further hook calls stay quiet. Normal hook-mode failures exit 0 rather than blocking your work.

One hook response carries two notices. This example uses **fictional values**. The actual event name matches the hook that ran.

```json
{
  "systemMessage": "Model fallback recorded: claude-opus-5-5 -> claude-opus-4-8; category: cyber; time: 2026-12-06T01:23:45.678Z.",
  "hookSpecificOutput": {
    "hookEventName": "UserPromptSubmit",
    "additionalContext": "Model fallback recorded: claude-opus-5-5 -> claude-opus-4-8; category: cyber; time: 2026-12-06T01:23:45.678Z. Tell the user. Ask whether to continue permitted work with the current model or stop."
  }
}
```

`systemMessage` is the warning for you; `additionalContext` is for Claude. Once informed, decide whether to continue permitted work on the current model or stop. A separate conversation uses the model available under its own settings; this is not a guarantee of a particular model. Whether `/model` can change a fallback in an existing session is version-dependent and has not been tested here. The hook never changes models, retries or rewrites requests, bypasses a decision, or sends transcripts anywhere. See the [official hook reference](https://code.claude.com/docs/en/hooks) for event and output semantics.

### Optional: notice an unexpected model

If you deliberately use just one model family, set `CLAUDE_EXPECTED_MODEL_PREFIX` in the environment that starts Claude Code, for example to `claude-opus-5`. In the absence of an explicit record, the hook checks the last main-thread assistant model in the data it examines; it ignores sidechain assistant messages. A prefix mismatch can be a normal model choice. It is **not** proof of a refusal or proof that the earlier model had that prefix. Leave the variable unset for explicit markers only.

### Count recorded fallbacks

Run these from the repository (or give the path to the installed script). The commands read transcripts without changing them or marking an alert as seen.

```sh
python3 model_fallback_alert.py --scan-all                 # default: ~/.claude/projects
python3 model_fallback_alert.py --scan-all "./sample-logs" # scan this tree instead
python3 model_fallback_alert.py --scan "./session.jsonl"   # one signal as JSON, or null
```

Example `--scan-all` output (synthetic; columns are separated by tabs):
```text
Time                     Category  Original        Fallback        File
2026-12-06T01:23:45.678Z  cyber     claude-opus-5-5  claude-opus-4-8  demo.jsonl
Total: 1
```

The total counts explicit **rows**, not distinct sessions; two records in one file count as two. Full-history scans can find older records outside the live hook's initial 4 MiB window. The report contains event metadata and filenames, not prompts, replies, or refusal explanations. Treat it as private if you share diagnostics.

## Troubleshooting and limitations

Silence is normal without a match. If you expected an alert, check that both entries appear in `/hooks`, that their Python command resolves, and that you can read the transcript. An alert can only appear after a configured hook runs and the relevant record is on disk. Missing fields, schema changes, or a missing transcript limit what this tool can detect. A zero history count means no matching rows were found in the readable files, not that no model switch ever happened.

## Updates

[Updates on X](https://x.com/IFD_OCO) · [GitHub Issues](https://github.com/IFD-OCO/claude-model-fallback-alert/issues) · [More projects by IFD-OCO](https://github.com/IFD-OCO)

## License

[MIT](LICENSE) © 2026 IFD-OCO.

## 日本語

Claude Code の会話記録にモデル切り替えの印が出たら、次の質問時かツール使用後に、その会話で一度だけ知らせます。画面には元と先のモデル・分類・記録時刻を表示し、Claude にも同じ情報を渡します。回答の出来から判定したり、モデルを戻したり、依頼を送り直したりはしません。

Python 3.8 以上があれば使えます。上の「Install or update」の手順でスクリプトを `~/.claude/hooks/` に置き、設定に2つのフックを追加してください。既存の配列は残します。Windows では2か所とも `py -3` と実際のスクリプトの絶対パスを指定します。過去に記録された回数を見るだけなら、フックの設定は不要です。リポジトリ内で `py -3 model_fallback_alert.py --scan-all`（macOS・Linux は `python3`）を実行してください。件数は会話数ではなく記録の行数です。会話本文は表示せず、外部にも送りません。
