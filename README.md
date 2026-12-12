# Helm

Helm is a small app on your own computer for working with AI coding agents (Claude Code or Codex) on your projects.

- **Projects:** start a new one or add a folder you already have. Helm sets it up with its rules and skills.
- **Chats:** several per project, sharing the project's memory. When an agent wants to run something that isn't
  on your allow list, you get Allow and Deny buttons.
- **One-shot runs:** describe an app or a task in one line. Helm plans it, builds it in parallel cells, checks it,
  reviews it and writes a report, and asks you only where your answer matters.
- **Rules, hard rules and skills:** switch any of them on or off, for every project or for one, and write your own.

Helm runs only on your computer (it answers on 127.0.0.1) and drives the official command-line tools, so the work
it does uses your own Claude or Codex plan.

## What you need

1. Python 3.8 or newer: <https://www.python.org/downloads/> (on Windows, tick "Add python.exe to PATH").
2. Git: <https://git-scm.com/downloads>.
3. Claude Code or Codex, installed and signed in with your account.

## Start it

Download this repository (Code → Download ZIP) and unzip it, or clone it. Then double-click `Helm.bat` on Windows,
`helm.command` on macOS, or run `helm.sh` on Linux. A small window opens and Helm opens in your browser. Keep the
window open while you use Helm; closing it stops Helm.

Each project's chats and run records stay in that project, in its `.ai-work` folder. Helm's own data (the list of
your projects, your own rules and skills, and working copies during a run) is in Helm's data folder:
`%LOCALAPPDATA%\Helm` on Windows, `~/Library/Application Support/Helm` on macOS and `~/.local/share/helm-app` on
Linux. The settings you save are kept in `app/config/local.json`, which is not part of this repository.

## License

MIT: see [LICENSE](LICENSE).
