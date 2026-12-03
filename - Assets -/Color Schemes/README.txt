Bandcamp Player - Custom themes
================================

Place .css files in the Dark or Light folders to use them as "Custom" themes (Settings → Theme... → Custom Dark and Light).

File naming: use "Scheme_YourName.css" (e.g. Scheme_Ocean.css). The menu will show "YourName" or "Ocean" as the theme name.

Format: in your .css file, define :root variables with semantic names. Example:

  :root {
    --bg-main: #2b2b2b;
    --text-primary: #e0e0e0;
    --accent: #4a90e2;
    --border: #3a3a3a;
    ...
  }

Supported keys (use hyphens in CSS): bg-main, bg-raised, bg-hover, bg-pressed, bg-overlay, text-primary, text-secondary, text-disabled, accent, accent-hover, accent-muted, border, border-strong, loading-accent, icon-default.

Any missing keys fall back to the built-in dark theme. See Scheme_Ocean.css for a full example.
