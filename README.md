# Reel desk

Pick an art style, type a quote. ChatGPT writes the story, Gemini draws it, ChatGPT (or Codex) cleans the pictures and Claude Code makes the video.

## Start

1. Install Python 3.10 or newer (python.org, tick "Add to PATH").
2. Double-click `start.bat` (Windows) or run `./start.sh` (Mac, Linux). The first start takes a few minutes.
3. Your browser opens http://localhost:8917. Keep the black window open while you work.
4. To restart (after an update, or if it gets stuck), double-click `restart.bat`. It closes the old window and opens a new one.

## Connect once

- **Gemini and ChatGPT on the web** draw the pictures, write the story and clean the markers, each in a browser with your own sign-in (no keys). In Settings, under Browsers, each site has its browser, debugging port, profile folder and profile name. Point them at a profile you already use (for example vidgen's: Gemini in Edge on port 9222, ChatGPT in Brave on port 9223). If that browser is already open on its port, it is used as it is. Otherwise press "Open Gemini to sign in" / "Open ChatGPT to sign in" once.
- **Claude Code, for the review and the video.** `npm install -g @anthropic-ai/claude-code`, then run `claude` once and sign in.
- **Codex (optional).** `npm install -g @openai/codex`, then `codex login`. Choose it in Settings, under "Who does what", to write the story or remove markers with your ChatGPT plan without the browser.
- **A Gemini key (optional).** With a key, style analysis goes through it, and you can draw with Gemini without the browser (Google charges per picture).

Settings shows whether each one is ready.

## Make a reel

The four big steps at the top go in order. Click any of them to go back.

1. **Art style.** Pick a style from the library, or press "New style": type the style prompt, or drop in sample pictures and press "Analyse the samples with Gemini" to have it written for you. Styles are kept for every reel.
2. **Story.** Type the quote (and your own idea, if you have one) and press "Write the story". ChatGPT writes 4 to 10 short lines, as many as the story needs, and checks the facts (in its browser window: don't click in it). Fix a line by typing, or say what feels off and press Rewrite. Claude then reviews the story as an editor: does each line follow from the one before ("so" or "but", never "and then"), is the turn caused by something you can see, is the quote earned. "Fix these" has ChatGPT rewrite it from that review. Choose the reviewer and Claude's model in Settings (a review uses Claude Code's sign-in, takes about 20 seconds and uses no tools). Press "The text is good" when it makes sense.
3. **Images.** Press "Draw N pictures" (a story has 4 to 10, as many as it needs). Gemini on the web draws them one by one with the model set in Settings (for example Helium, the fast one), in its own browser window: don't click in it while it works. Then press "Remove markers" to clean Gemini's sparkle from the corners (ChatGPT on the web, or Codex).
4. **Video.** Press "Make the video with Claude". The app gets the captioned frames and the music ready, then Claude Code makes the video with its Remotion skills. It takes 5 to 15 minutes. Download it and copy the post text.

## Good to know

- **Different Gemini model:** Settings, "Gemini model to pick" (the name in Gemini's model menu).
- **Change what Claude does:** Settings, "What Claude is asked to do". Claude works in the reel's `claude-video` folder, with `frames/`, `music.wav` and `brief.json`.
- **No browser?** Draw with Codex or a Gemini key instead (the menu next to "Draw"), or press "Copy prompt" under a picture, make it yourself, then click the sheet and paste the picture.
- **A moving picture:** drop an MP4 clip on any sheet and it is used instead of the drawing.
- **Refused picture:** press "Reword the scene" and ChatGPT writes a different scene for it.
- **If Gemini's or ChatGPT's page changes** and something stops working, a screenshot is saved in `browser-shots/`.
- Replaced pictures (also the ones with the marker) are kept in the reel's `old` folder.
- Everything is in `reels/` and `styles/`. Your Gemini key is in `settings.json` on this computer; don't share that file.

## Files

`app.py` the server, `makers.py` ChatGPT, Codex, Gemini and Claude, `web_ai.py` Gemini and ChatGPT in the browser, `styles.py` the style library, `film.py` captions and frames, `tune.py` the music, `static/` the page.
Test everything without accounts: `python tests/test_app.py`.

Fonts: Kalam, Patrick Hand and Familjen Grotesk, all under the SIL Open Font License (see `fonts/`).
