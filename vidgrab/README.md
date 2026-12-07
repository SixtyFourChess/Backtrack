# VidGrab

Save YouTube, Instagram and TikTok videos as MP4 or MP3 files for offline watching. It runs on your own computer with a simple browser interface, powered by [yt-dlp](https://github.com/yt-dlp/yt-dlp).

## Setup (once)

1. Install Python 3.9 or newer from [python.org/downloads](https://www.python.org/downloads/). On Windows, tick **"Add python.exe to PATH"** in the installer.
2. On this page, click the green **Code** button → **Download ZIP**, unzip it, and open the `vidgrab` folder.

## Start it

- **Mac:** right-click `Start VidGrab (Mac).command` → **Open** → **Open**. You only need to do this the first time; after that a double-click works.
  - If it says you don't have access privileges, run this once in Terminal: `chmod +x ~/Downloads/backtrack-main/vidgrab/*.command`
- **Windows:** double-click `Start VidGrab (Windows).bat`. If you see "Windows protected your PC", click **More info** → **Run anyway**.
- **Linux:** `./start-vidgrab-linux.sh`

The first launch spends about a minute setting up, then VidGrab opens in your browser at `http://localhost:8765`. Keep the terminal window open while you use it, because closing it quits the app.

## Use it

Paste links (one per line), pick a quality and hit **Download**. Files save to `Downloads/VidGrab/YouTube`, `/Instagram` and `/TikTok`.

| Quality | Output |
|---|---|
| Best / 1080p / 720p / 480p | MP4 (H.264), which plays on phones, TVs and everything else |
| Audio only | MP3 |

## If a download fails

- **Instagram** (and private or age-restricted videos) usually needs you logged in. Set **Use login from** to the browser where you're signed in, then hit **Retry**.
  - With Chrome on Windows, close Chrome first if you get a "could not copy cookie database" error.
  - With Safari on a Mac, turn on Full Disk Access for Terminal in System Settings → Privacy & Security.
- **These sites break downloaders all the time.** The launcher updates yt-dlp every time it starts, so close VidGrab and start it again.

## Get videos onto your phone

Start it in LAN mode and open the **Phone:** address it prints on your phone (same Wi-Fi). Tap **Save** on a video to keep it.

- Mac: `./"Start VidGrab (Mac).command" --lan`
- Windows: `.venv\Scripts\python vidgrab.py --lan`

Only do this on a network you trust, because anyone on it can reach the page.

## Options

| Flag | What it does |
|---|---|
| `--folder PATH` | Save somewhere else |
| `--port 9000` | Use a different port |
| `--lan` | Let phones and tablets on your Wi-Fi use it |
| `--no-browser` | Don't open the browser automatically |

---

For personal offline viewing. Don't reupload other people's videos.
