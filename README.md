# Reel desk

Pick an art style, type a quote. ChatGPT writes the story, Gemini draws it, ChatGPT (or Codex) cleans the pictures and Claude Code makes the video.

## Start

1. Install Python 3.10 or newer (python.org, tick "Add to PATH").
2. Double-click `start.bat` (Windows) or run `./start.sh` (Mac, Linux). The first start takes a few minutes.
3. Your browser opens http://localhost:18917. Keep the black window open while you work.
4. To restart (after an update, or if it gets stuck), double-click `restart.bat`. It closes the old window and opens a new one.

## Connect once

- **Gemini and ChatGPT on the web** draw the pictures, write the story and clean the markers, each in a browser with your own sign-in (no keys). In Settings, under Browsers, each site has its browser, debugging port, profile folder and profile name. Point them at a profile you already use (for example vidgen's: Gemini in Chrome on port 19224, ChatGPT in Brave on port 19223, with the profile folders `browser-profile-gemini` and `browser-profile-chatgpt` inside vidgen's folder). If that browser is already open on its port, it is used as it is. Otherwise press "Open Gemini to sign in" / "Open ChatGPT to sign in" once.
- **Claude Code, for the review and the video.** `npm install -g @anthropic-ai/claude-code`, then run `claude` once and sign in.
- **Codex (optional).** `npm install -g @openai/codex`, then `codex login`. Choose it in Settings, under "Who does what", to write the story or remove markers with your ChatGPT plan without the browser.
- **A Gemini key (optional).** With a key, style analysis goes through it, and you can draw with Gemini without the browser (Google charges per picture).

Settings shows whether each one is ready.

## Make a reel

The five big steps at the top go in order. Click any of them to go back.

1. **Art style.** Pick a style from the library, or press "New style": type the style prompt, or drop in sample pictures and press "Analyse the samples with Gemini" to have it written for you. Styles are kept for every reel.
2. **Direction.** Type the quote (and your own idea, if you have one) and press "Draft 4 directions". ChatGPT proposes four directions (each one the whole story in two or three sentences and what makes it surprising, in English and Vietnamese), avoiding the quote's obvious, literal picture. Pick one with "Write this one", or press "Other directions" for four new ones unlike those turned down ("New directions" also works on a written story, which stays until you pick one, or press "Keep the current story").

   **Quote ideas for today.** No quote yet? Press "Câu nói hôm nay · Quote ideas for today" next to the quote. The app collects quotes from free quote-of-the-day sites (ZenQuotes, BrainyQuote, Wikiquote, FavQs), leaves out the ones you already made into a reel and the ones too long for a caption, and Claude scores each one by how good a story it can become: story 30%, surprise 25%, emotion 20%, today's mood 15%, fit with your reels 10%. A quote with no room for surprise scores at most 6, one with no story at most 5. Claude also adds a few well-known quotes that fit the day, and leaves out political, hateful or wrongly attributed ones (they show at the end under "Show all", with the reason). Each card has the quote in Vietnamese and a story idea. "Use this quote" puts it in the quote box. The list is kept for the day; "Find again" makes a new one (about three minutes).
3. **Story.** ChatGPT writes the direction you picked in 4 to 10 short lines, as many as the story needs, and checks the facts (in its browser window: don't click in it). Fix a line by typing, or say what feels off and press Rewrite. Claude then reviews the story as an editor: does each line follow from the one before ("so" or "but", never "and then"), is the turn caused by something you can see, is the quote earned. "Fix these" and Rewrite go on in the same ChatGPT chat that wrote the story, so it remembers the rules, its reasons and your earlier comments, and it works from the text as you last edited it. Choose the reviewer and Claude's model in Settings (a review uses Claude Code's sign-in, takes about 20 seconds and uses no tools). Press "The text is good" when it makes sense. Press **Tiếng Việt** next to the title to read the story in Vietnamese: Claude Sonnet translates every caption and picture, the characters and the quote, and explains in a few sentences how the story works (about 30 seconds, using Claude Code's sign-in). It stays on for every reel, and a new or rewritten story is translated again by itself.
4. **Images.** Press "Draw N pictures" (a story has 4 to 10, as many as it needs). Gemini on the web draws them one by one with the model set in Settings (for example Helium, the fast one), in its own browser window: don't click in it while it works. Then press "Remove markers" to clean Gemini's sparkle from the corners (ChatGPT on the web, or Codex).
5. **Video.** Every scene lasts 4, 6 or 8 seconds: time to read the caption and then to look at the picture, and 8 for the ending. Choose another length per line under "Scene, movement and sound" (or next to the line on the Story step). Press "Make the video with Claude". Claude looks at each picture, marks the parts that can move (heads, arms, tails, eyes) and writes how they act out the line. Three Claudes work side by side, each on a few scenes. The app then moves those parts, like a paper puppet, brings the caption in word by word, writes the music and renders the video. Download it and copy the post text. A line with a clip keeps the clip; around it Claude adds camera moves, small ink effects (!, ?, an angry scribble, sweat, dirt), a few scene changes (a whip or the old cartoon circle) and the sounds that go with them.

   **Real animation with Google Flow (optional).** On the Images step, press "Animate with Flow" on a picture, or animate all of them. Claude writes what happens (you can edit it under "Scene, movement and sound" and animate again), and Flow (Veo 3.1 Lite) makes a clip that starts on your picture: 5 Flow credits and about 2 minutes each. Claude then looks at the finished clip: if somebody slides out of the picture near the end, the clip is cut before that, and if it breaks too early the card says so, so that you can animate it again. "Use the picture" goes back. It uses the same Flow tool, `google-flow-browser-mcp`, as vidgen; clips are made one at a time with short pauses, because Flow blocks accounts that hurry.

   **Music.** Under the post text on the Video step, choose where the music comes from. "Written for the story": Claude reads the whole story and writes one piece for it (chords, a tune that returns, where it grows, where it goes silent), played on recordings of a piano, cellos and violins from `sounds/` (CC0, no credit needed). Say in your own words how it should sound and press "New music": it takes about a minute and only changes the sound, not the pictures. "Earlier music" goes back. "My own file" uses a song of yours; only use music you may post. "Simple tune" is the old music that follows each line's mood, and what a reel has until you choose something else. "Make it again" runs everything again: new music, new acting, new drawing; your story and pictures stay. Happy with the music? Tick "Keep this music when making the video again": "Make it again" then keeps it, and if a scene got longer or shorter Claude only fits the music to the new lengths. The comment you type is sent with "Remake with my comment" and shown as "Last comment" afterwards.

## Good to know

- **Different Gemini model:** Settings, "Gemini model to pick" (the name in Gemini's model menu).
- **Change what Claude does:** Settings, "What Claude is asked to do". Claude works in the reel's `claude-video` folder, with `look/` (the pictures with a grid) and `brief.json`, and writes `acting/1.json`, `acting/2.json`... To change a movement yourself, edit the file of that scene and run `python film.py reels/<id> --acting`; `python puppet.py reels/<id> sheet 3` shows frames of scene 3. The format is explained at the top of `puppet.py`.
- **No browser?** Draw with Codex or a Gemini key instead (the menu next to "Draw"), or press "Copy prompt" under a picture, make it yourself, then click the sheet and paste the picture.
- **A moving picture:** drop an MP4 clip on any sheet and it is used instead of the drawing.
- **Refused picture:** press "Reword the scene" and ChatGPT writes a different scene for it.
- **If Gemini's or ChatGPT's page changes** and something stops working, a screenshot is saved in `browser-shots/`.
- **What is it doing?** The black window logs everything as it happens: what you press and change, each step in the Gemini and ChatGPT browsers, what Claude is doing, how long it took, and the reason when something fails. Your Gemini key is never logged.
- Replaced pictures (also the ones with the marker) are kept in the reel's `old` folder.
- Everything is in `reels/` and `styles/`. Your Gemini key is in `settings.json` on this computer; don't share that file.

## Files

`app.py` the server, `makers.py` ChatGPT, Codex, Gemini and Claude, `web_ai.py` Gemini and ChatGPT in the browser, `styles.py` the style library, `film.py` captions, frames and the final render, `puppet.py` moving parts and moving words, `flow.py` and `flow_clip.mjs` clips from Google Flow, `tune.py` the music, `quotes.py` the quote ideas for today, `desklog.py` the log in the window, `static/` the page.
Test everything without accounts: `python tests/test_app.py`, `python tests/test_chat.py` and `python tests/test_puppet.py`.

Fonts: Kalam, Patrick Hand and Familjen Grotesk, all under the SIL Open Font License (see `fonts/`).
