================================

Bandcamp Player Themes

================================

================================
Album Themes
================================

When enabled, the app pulls colors directly from the current Bandcamp page, so every album can have its own unique look.

Save (optional)
If you like how an album looks you can save it and use it for other pages or across the whole app. You can also edit saved palette to suit your taste! 

Prefer Saved (optional)
Saved palettes will be linked to the URL it was saved from - When this option is enabled the app will use the saved palette from the Album folder instead of re-sampling colors each time. 

Apply to Current URL (optional)
When editing saved palettes you have the option to Apply to Current URL - this will save or overwrite the palette linked to the current URL.

Behind the scenes
Saved album themes are stored as .css files in your Themes/Album folder and linked to their original album URL.

Important: The App creates and uses the Album folder to store URL related palettes, renaming this folder will result in loss of URL connection.  

================================
Create Custom Themes
================================

You can use the Create Theme Button to edit and save your own custom themes which can later be applied across the app or applied to specific URLs when using the Album Theme option. 

Note: The App will dynamically load whichever files and folder are found in Themes, so you can 
easily sort and renamed folders the way you prefer. 

File naming: 
Use "Scheme_YourName.css" (e.g. Scheme_Ocean.css). The menu will show "YourName" or "Ocean" as the theme name.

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
