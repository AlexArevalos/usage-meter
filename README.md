# Usage Meter

See how much Claude and Codex you’ve used, when each limit resets, and whether you’re on pace to hit it. Usage Meter is a small Windows tray widget that remembers the last reading for each account you switch between.

[Download the ZIP](https://github.com/AlexArevalos/usage-meter/archive/refs/heads/main.zip) · [Install](#install) · [How it works](#how-it-works) · [Privacy](#privacy)

<p align="center">
  <img src="docs/used.png" width="355" alt="Used view with three Claude workspaces, a cooldown countdown, and one Codex account">
  <img src="docs/left.png" width="355" alt="Left view showing remaining percentages for the same fictional accounts">
</p>

<p align="center"><em>Both screenshots use fictional accounts.</em></p>

## Install

You’ll need **Windows x64** and standard **64-bit Python 3.13 or 3.12** from [python.org](https://www.python.org/downloads/windows/). Include the Python launcher and pip. Keep Python installed while using the widget.

1. [Download the ZIP](https://github.com/AlexArevalos/usage-meter/archive/refs/heads/main.zip), right-click it, and choose **Extract All**.
2. Open the extracted folder and double-click **Install.cmd**. The first install needs internet access to download the pinned dependencies from PyPI.
3. Open **Usage Meter** from the desktop or Start menu. You can then delete the extracted folder.

The installer creates a private Python environment under your Windows profile. It doesn’t require administrator access, change your global Python packages, or turn on startup by default.

## Connect your accounts

Sign in through the official apps as usual. You can use either provider or both.

| Client | Getting a reading | Refresh behavior |
| --- | --- | --- |
| Codex | Sign in to Codex with ChatGPT. The widget needs a local Codex executable that supports the [app server](https://developers.openai.com/codex/app-server/). | Checks the current account on launch, every five minutes, and when you click Refresh. API-key sessions don’t supply subscription percentages. |
| Claude Desktop | Open **Settings → Usage** in Claude Desktop. | Checks for changes to local usage files every ten seconds. The percentage changes when Desktop writes a new sample. |
| Claude Code | Run `/usage` in Claude Code. | By default the widget reads the local cache. To have Refresh run `/usage` for you, open **⋯ → Choose Claude Code folder** and select a folder you already trust in Claude Code. |

For automatic Claude Code checks, enable **Check Claude every 15 min while active** in the menu. Checks pause after 15 minutes without keyboard or mouse input. Running `/usage` can add an entry to Claude Code history. **Forget Claude Code folder** turns off these checks and returns to reading the local cache.

To add another account, switch in the official client, get a reading, then click Refresh. **Saved** means you’re seeing the last reading for that account. Its reset countdown can keep ticking while you’re signed out, but you’ll need to switch back for a new percentage. Claude rows are grouped by workspace.

## Reading the widget

- Switch between **Used** and **Left** with **Ctrl+L**. Hover over a row for the source, reading time, exact reset times and forecast details.
- **100% used** shows a cooldown and the local reset time when the client supplies one. A dash means the time is unknown or the reading expired.
- Click a name to rename or hide it. Use **⋯ → Show hidden accounts** to restore it.
- Drag the header to move the widget. The pin keeps it on top. **Start with Windows** is optional.
- Click **–** or press **Esc** to minimize to the Windows taskbar. Click the taskbar button to restore the widget.
- Choose **⋯ → Hide in system tray** to remove the widget from the taskbar. Click the tray icon or reopen the shortcut to bring it back.
- Press **Ctrl+R** to refresh or **Ctrl+Q** to quit.

## How it works

Codex readings come from the local CLI’s `account/read` and `account/rateLimits/read` calls over standard input and output. The widget checks the account again before saving the result so a sign-in change during a refresh can’t mix the two readings.

Claude readings come from local client files. Desktop sometimes reports a percentage without a reset time. When a weekly reading reaches 100%, Usage Meter also checks for a matching structured limit notice in that workspace’s local session files. If the client hasn’t supplied a timestamp, the widget leaves it blank.

The forecast estimates **when you might hit a usage limit**. It starts with your average since the quota window opened. For longer windows, once the first day has passed, it prefers a measured change over the last 4 to 24 hours when available. It shows the first limit you might hit or the estimated percentage left at reset. Estimates need a known window, a reset time, and a fresh reading. Changes in pace can move the estimate. Subscription billing and renewal dates are outside its scope.

## Privacy

Usage Meter has no hosted backend, telemetry, or sign-in form. The official clients may contact their providers when checking usage. The widget reads account and usage information from `%USERPROFILE%\.claude.json` and files under `%APPDATA%\Claude`. It watches the modification time of Codex’s `auth.json` to detect switches without reading its contents.

**Treat the following local files as private.** They’re plain text in `%LOCALAPPDATA%\Usage Meter`.

| File | What it contains |
| --- | --- |
| `readings.json` | Account identifiers, email or workspace names, plans, saved percentages, recent samples, reset times, aliases and hidden accounts |
| `settings.ini` | Display preferences, window position, and the Claude Code folder if you selected one |

The widget doesn’t save login tokens or conversation text. Hiding a row keeps its saved data. Renaming a row leaves the original name available in its tooltip. Check screenshots before sharing them and leave personal files out of bug reports.

## Updates and troubleshooting

**Update** by quitting the widget from the tray, extracting a fresh ZIP, and running **Install.cmd** again. Existing readings and preferences are preserved.

**Missing readings** usually mean the local client needs to refresh. Check the official client’s usage screen first. Usage Meter looks for native executables in common app and npm locations and on your Windows PATH. Local Claude file formats can change between client versions. An unavailable reading is never assumed to be zero.

**Uninstall** by turning off **Start with Windows**, quitting the widget, and removing its desktop and Start menu shortcuts. Delete `%LOCALAPPDATA%\Usage Meter` to remove the environment, settings and saved readings.

## Development

Run these commands in PowerShell from the extracted source folder on Windows. The tests use synthetic data and temporary folders.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: --require-hashes -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe meter.py
```

## License

Usage Meter is an independent project licensed under the [GNU General Public License v3.0](LICENSE). It’s unaffiliated with Anthropic and OpenAI.
