## What's new in 1.2.3

- **Lyrics from a longer version** (an album edit with an extra chorus, for example): when the lyrics repeat a
  line your version doesn't sing and there's no singing time left for it, new charts leave it out instead of
  squeezing it in and pushing the next lines out of place (New Order - World in Motion).

## New in 1.2.2

- **YouTube "Sign in to confirm you're not a bot"**: the Song Downloads queue now pauses (the song waits
  instead of every song failing), and Music Search and Better Video(s) stop asking YouTube. If it keeps
  happening, sign in to YouTube in Firefox and set **Use my YouTube login from** to *Firefox* on the
  Song Downloads tab (off unless you choose it; your Google account is then used for YouTube).
- **Words no longer run together** in the UltraStar File Editor and Preview Song for charts that put
  the space at the end of a word (UltraSinger and many hand-made charts), e.g. "wouldlike".

## New in 1.2.1

Fixes for 1.2.0:
- No more silent playback: muting or turning down a Watch window no longer silences every later
  Preview Song, Watch or UltraStar File Editor, and closing one player window no longer takes the
  music away from another that is still open.
- Better Video(s): no more "Item ... already exists" errors after **Replace Selected** while a search runs.
- A new mp3 of the same size as the song's old one, or a karaoke file changed within the same second,
  could be taken for "unchanged": the old mp3 was kept, or no backup made. Files are now compared byte for byte.

Also new: **Year/Genre** with several songs selected looks every one up again (also those that already
have both) and shows what would change before writing; untick any you set yourself.

See 1.2.0 below for everything new in this version line.

## New in 1.2.0

**Health Check fixes more by itself**
- The Fix column says what can be done: Auto, Restore, Repair, Find Cover, Generate (blank = needs you).
- **Fix** now also mends overlapping and zero-length notes, a missing E line, a #GAP with text in it,
  file names pointing at missing files (when another file in the folder fits) and old leftover temp files.
  Only the fixed lines change; a broken #BPM is restored from the newest good backup.
- **Queue Fixes** sends the rest to Song Downloads (repair music/video), the cover search and the Generator.
- **Undo Last Fix Run** puts every karaoke file of the last Fix back. Click a heading to sort the list.

**Better videos**
- **Better Video(s)...** (Inventory and Health Check) searches YouTube for a video that matches as well,
  is about as long as the song and has a sharper picture; tick and **Replace Selected**. Match levels
  (High / Medium / Low), lengths and tooltips explain each find.
- **Watch** shows a candidate video under your song's own music and words, and starts in seconds.
- Age-restricted YouTube videos: an automatic pick tries the next match; a hand-picked one says so in one line.

**Inventory and editor**
- New **Resolution** column (sortable, filter `res<720`); hover the Cover tick to see the cover.
- The UltraStar File Editor outlines notes that overlap the next one in red.

**Safer and smoother** (desk-check fixes)
- No more freezes: renames, deletes, generation checks and file reads run in the background.
- Data safety: atomic writes, backups before every change, Recycle Bin checks, renames that undo on failure,
  repairs that keep the old file until the new one is in place, CP1252 charts kept byte for byte.

## Install

1. Download **UltraStarSongManager-Setup-*.exe** below and run it (no administrator rights needed).
   Windows SmartScreen may warn about an unknown publisher: click *More info*, then *Run anyway*.
2. Setup downloads Python and the AI libraries into the app's folder (about 3 GB with an
   NVIDIA graphics card, about 1 GB without). A progress bar shows how far it is.
3. Start **UltraStar Song Manager** from the Start menu or the Desktop shortcut and pick the
   folder for your song library.

Prefer no installer? Download the **.zip**, unzip it anywhere and double-click **Install.bat**,
then **run.bat**. Details and troubleshooting: see the README.
