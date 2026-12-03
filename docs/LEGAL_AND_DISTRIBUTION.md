# Legal approach and distribution (v4.0+)

Beni's Bandcamp Player is **free proprietary freeware**, not open source.

- **Your code:** copyright by bshurikan; users get a limited license via `EULA.txt`.
- **Qt stack:** **PySide6** (LGPL) — no Riverbank commercial fee; ship `THIRD_PARTY_NOTICES.txt` and comply with LGPL offer-of-source expectations for Qt/PySide.
- **Official builds only:** GitHub Releases + Ko-fi pointing to the same releases.

Files in the repo root:

| File | Purpose |
|------|---------|
| `EULA.txt` | End-user license; installer "I agree" (`LicenseFile` in Inno) |
| `THIRD_PARTY_NOTICES.txt` | LGPL/Qt and other bundled library notices |

Have a lawyer review before a wide public launch.

---

## GitHub README — what to change (legal / positioning)

Your live GitHub README may differ from the copy in this repo. Update the **published** README with these points:

### Remove or reword

- **"Open-source project"** / **"read the code on GitHub"** as implying anyone may redistribute your **compiled** build.
- **MIT license badge** or "licensed under MIT" for the **application** (MIT is fine for *other* projects like Parabolic; it is not your distribution model).
- Wording that suggests the **installer/exe** is freely rebrandable or resellable.

### Add or clarify

1. **Copyright** — e.g. `Copyright © 2026 bshurikan. All rights reserved.`
2. **License type** — "Free proprietary software. Use is governed by the End User License Agreement (`EULA.txt`) included with official releases."
3. **Not open source** — "Source may be visible on GitHub for transparency and issue reporting; that does not grant permission to redistribute modified or commercial builds."
4. **Official downloads** — "Download only from [GitHub Releases](https://github.com/bshurikan/Beni-BandcampPlayer/releases). Other mirrors are not authorized."
5. **Bandcamp** — "Not affiliated with Bandcamp. You must comply with Bandcamp's terms when using the service."
6. **Third-party** — "Includes PySide6/Qt and other libraries; see `THIRD_PARTY_NOTICES.txt` in the install folder."
7. **Support** — Ko-fi link as **optional donation**, not a purchase of rights.
8. **SmartScreen** — Keep "unsigned" / "Run anyway" guidance; drop "because it's open source."

### Optional README sections

- **Developer setup** — `pip install -r requirements.txt` (PySide6) for running from source; separate from end-user license.
- **Building** — pointer to `docs/PYSIDE6_MIGRATION.md` and `docs/INNO_SETUP_INSTALLER.md` for maintainers only.

### Release assets (your plan)

| Asset | Notes |
|-------|--------|
| `BenisBandcampPlayer-Setup-4.0.exe` | Inno installer; EULA at install time |
| Portable zip | Full `dist\Beni's Bandcamp Player\` folder including `EULA.txt` and `THIRD_PARTY_NOTICES.txt` |

Pin **Python 3.11.x** for builds (see `Build_Pyinstaller_EXE.bat`).

---

## Code signing

**There is no free Authenticode certificate** that removes SmartScreen for unknown publishers.

| Option | Cost | Effect |
|--------|------|--------|
| **Unsigned** (current) | $0 | Testers use "More info → Run anyway"; reputation builds slowly |
| **Self-signed** | $0 | Still shows warnings; not useful for public trust |
| **Standard OV code signing** | ~$200–400/year | Signed Setup.exe; SmartScreen may still warn until reputation builds |
| **EV code signing** | ~$400–700+/year | Strongest SmartScreen trust; hardware token |

**Recommendation:** Skip signing until public beta; use README + GitHub Releases for trust.

When you have a cert: sign `Beni's Bandcamp Player.exe`, `update_helper.exe`, hotkeys exe, then the Inno `Setup.exe` with `signtool` and a timestamp server. See `docs/INNO_SETUP_INSTALLER.md`.

---

## Checklist before tagging a release

- [ ] Fresh `Build_Pyinstaller_EXE.bat` on **Python 3.11.x**
- [ ] Smoke-test frozen exe
- [ ] `Build_Inno_Installer.ps1` — `LicenseFile` enabled
- [ ] Portable zip includes `EULA.txt` + `THIRD_PARTY_NOTICES.txt`
- [ ] GitHub README updated per section above
- [ ] `launcher_manifest.json` version matches release
- [ ] Lawyer review of `EULA.txt` (optional but advised)
