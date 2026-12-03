# Running the app from a shared or synced folder (work + home)

If you use the same Bandcamp Player app folder on both work and home (e.g. via OneDrive, Dropbox, or a network drive), **yes – that can lead to crashes and odd behavior**, mainly because some data the app writes lives **inside the app folder** and is not designed to be shared or synced between two machines.

---

## Where the app stores data

| What | Location | Shared if app folder is synced? |
|------|----------|----------------------------------|
| **webengine_storage** | `Beni's Bandcamp Player/webengine_storage/` | **Yes** – inside app folder |
| **settings.json** | `Beni's Bandcamp Player/settings.json` | **Yes** |
| **Playlists** | `Beni's Bandcamp Player/Playlists/` | **Yes** |
| **Logs** | `Beni's Bandcamp Player/Logs/` | **Yes** |
| **Backups** (settings) | `Beni's Bandcamp Player/Backups/` or Qt AppData | Depends (see below) |
| **Auth backups** | Qt AppData or next to app folder | **Per-machine** when Qt uses AppData |
| **run_state.json** | Qt AppData or next to app folder | **Per-machine** when Qt uses AppData |
| **instance.lock** | Next to `settings.json` | **Yes** |

So when you say “they share everything except the file in the users directory”: the **code** and the items in the table that live under the app folder are shared. Anything that goes to the **user’s directory** (e.g. Qt’s AppData on Windows) is per-machine and not shared. The problem is that the most fragile data – **webengine_storage** and **settings.json** – is in the app folder, so it **is** shared.

---

## Why sharing/syncing that folder can cause crashes

1. **webengine_storage**
   - Used by Chromium (Qt WebEngine) for cookies, Local Storage, Session Storage, IndexedDB, and cache.
   - Uses SQLite and LevelDB, lock files, and expects **one process on one machine** to own the directory.
   - If the folder is synced (or on a network drive):
     - The other machine (or the sync client) can change or overwrite files while the app is running → **corruption**, “database is locked”, or crashes.
     - Sync can also pull in a different machine’s state and leave the app in an inconsistent state.
   - So **sharing or syncing `webengine_storage` between two computers is very likely to cause crashes or login/session issues.**

2. **settings.json**
   - Saved on many actions (volume, window size, playlists, etc.).
   - If both machines run the app and the folder syncs, you can get:
     - Last-write-wins overwriting the other machine’s settings.
     - Sync conflicts (duplicate/conflicting files) if the sync tool creates conflict copies.
   - Usually not a direct “crash” but can lead to **weird settings** or **lost preferences**.

3. **Playlists**
   - Same idea: edits on both machines can overwrite or conflict when synced.

So: **yes, sharing the app folder (and thus webengine_storage and settings) between work and home can lead to crashes**, mainly because of **webengine_storage** being shared/synced.

---

## What to do

- **Best: don’t share runtime data**
  - **Option A – Only share code:**  
    Keep the app folder in sync for **code only**. On each PC, run the app from a **local copy** of that folder (or use a copy that is not inside a synced folder). That way each machine has its own `webengine_storage`, `settings.json`, and `Playlists` on local disk, and they are not synced. No shared runtime data → no crashes from sharing.

  - **Option B – Exclude runtime data from sync:**  
    If the app folder must live inside OneDrive/Dropbox/etc., **exclude** from sync at least:
    - `webengine_storage` (entire folder)
    - `settings.json`
    - `Playlists`
    - Optionally `Logs` and `Backups`  
    Then each machine will have its own local copies of these (or the sync client will leave them out), so again runtime data is not shared.

- **Avoid**
  - Running the app on **both** machines while the same app folder is being synced.
  - Putting the app (or its data) on a **network drive** that both machines use at once; that’s effectively the same as sharing live data.

Summary: **Sharing “everything except the file in the users directory” means webengine_storage and settings are shared, which can definitely lead to crashes.** Use a setup where **webengine_storage** (and ideally settings/playlists) are **not** shared or synced between work and home (each machine has its own copy or they’re excluded from sync).
