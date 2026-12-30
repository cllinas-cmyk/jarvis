# Jarvis

One place for school, training, work, email and texts. Say "Hey Jarvis", or type.

Needs a Mac with Apple Silicon (M1 or later), macOS 14 or later, and a paid Claude plan. Nothing else to buy.

## Install or update

Open Terminal (press Command-Space, type Terminal, press Return), paste this and press Return:

```bash
cd "$(mktemp -d)" && curl -fsSL https://codeload.github.com/cllinas-cmyk/jarvis/zip/refs/heads/main -o j.zip && unzip -q j.zip && bash jarvis-main/install.sh
```

Sign in to Claude if a page opens. Jarvis then opens by itself. Click **Allow** when the Mac asks about the microphone.
From then on, double-click **Jarvis** on your Desktop. Closing its window keeps it listening. To stop it, right-click it
in the Dock and choose Quit.

## Connect your things

Click the **Connections** tab. Do any of them, in any order. Each one has its steps on screen.

- **Canvas:** sign in through the window Jarvis opens. It reads due dates and syllabi, nothing else. Check that UD allows
  it first: UD says only AI tools approved by UD IT may be used with university systems. The calendar link shares less.
- **Google Calendar:** comes with your Claude account. Connect it at claude.ai under Settings, Connectors. Jarvis shows every
  calendar in each account, checked every hour, and you can switch any of them off under the month.
- **Work schedule:** type the website, sign in, go to your shifts, close the window. Saving your login is optional.
- **Email:** uses every Gmail connected to your Claude account (claude.ai, Settings, Connectors). The Mac's Mail app can add others.
- **Texts:** needs Full Disk Access, a powerful Mac setting. Skip it if you'd rather not.
- **Garmin:** sign in once, then it updates every 15 minutes. It uses a free unofficial library that Garmin could break.
- **WHOOP:** make a free key once (about 5 minutes), then it updates every 15 minutes. It never needs your password.
- **Strava:** two ways, and you can use both.
  - *Every 6 hours, by itself:* Jarvis looks at your training log in its own private browser. Strava's terms don't allow
    automatic reading and it can suspend accounts for it, so this stays off unless you turn it on.
  - *A free copy of your whole history:* ask Strava for it, download it, click **Find it in my Downloads**. This is allowed.

## Your pages

The sidebar holds your pages: notes, lists, anything. Click + to start one and type. It saves by itself.

- Type `/` on an empty line for lists, tables, pictures, toggles and pages inside pages.
- Drop pictures and files straight onto a page.
- Each class gets its own page with its assignments, exams, files and notes. Canvas classes show up by themselves.
- On the School tab you can add, edit and delete. Deleting something from Canvas only hides it in Jarvis.
- Deleted pages go to the Trash, and ••• then Earlier versions takes a page back in time.
- Command and K finds anything.

## Updating

Jarvis checks this page for a new version every hour and tells you when there is one. Click **Update now**. It never updates
without your click, and it goes back to the old version if an update fails. To update by hand, run the install line again.

## Things to say

- "Add milk to my to-do list."
- "Quiz me on my chem notes."
- "Turn this page into a study guide."
- "Start my day."
- "I'm running a marathon May 2nd and want to break four thirty. Build my plan."
- Or open **Training** and click **Build my plan**. Your coach asks a few questions, builds it, then suggests changes as you go.
- Already have a plan? Drag the file onto the **Training** tab. PDF, Word, Excel and screenshots all work, and it's copied as it is.
- "I slept badly. Should I still run?"
- "Hey coach, what do you make of my running?" or "That run felt like a 7 and my shin is sore."
- "How did I train for my last half?" or "Give me my weekly training review."
- "What's due this week?" or "Quiz me for my chem exam."
- "Any new shifts?"
- "What's new in my email?" or "Text Mom I'll be home Saturday."
- "Pull up a video on foam rolling my shins."
- "Find me a good 10K near campus in March."
- "Go to my barber's website and book me in for Saturday morning."

## What it won't do

- Send, delete or change anything without a yes. No answer means no.
- Pay, buy, sign, or type passwords and card numbers on websites. It gets things ready and you finish.
- Submit Canvas work, open quizzes, or write assignments for you to hand in.
- Press things like Submit or Delete on your work site or other saved sites.
- Work while the Mac is asleep or Jarvis is closed.
- Replace a doctor or a human coach. Its race estimates are rough, and it can't see how you run. If something hurts, stop and see someone.

## If something's off

- **It can't hear you:** System Settings > Privacy & Security > Microphone, turn on Jarvis, then quit and reopen it. If
  Jarvis isn't listed, quit it and start it from Terminal instead with `~/Jarvis/.venv/bin/jarvis`.
- **Signed out of a site:** open Connections and sign in again. Schools and jobs sign you out now and then.
- **The voice sounds robotic:** the nicer one is still downloading (about 330 MB, once).
- **Anything else:** the file `log.txt` in the hidden folder `~/.jarvis` says what went wrong.

## Privacy

- Your voice becomes text on your Mac. The audio is never saved or sent.
- What you ask, plus the email, texts, pages, files and training details needed to answer, goes to Claude under your
  account and uses your plan's limits.
- Passwords: you type them into the real websites. If you choose to save your Strava or work login, it's kept in the
  Mac's encrypted Keychain and only ever typed into that site. It never goes to Claude. Garmin's is used once and not saved.
- The window Jarvis uses for general web tasks is separate from the one holding your sign-ins.
- Sign-ins and data stay in `~/.jarvis`, readable by your Mac account only. Don't share that folder.
- Web pages and emails can contain tricks aimed at AI. That's why sending always needs your yes: read what's on screen first.

To remove Jarvis, delete the app, `~/Jarvis` and `~/.jarvis`. Saved logins are in the Keychain Access app, under Jarvis.
The "Hey Jarvis" model is licensed for non-commercial use. The voice is Kokoro, which is open source.
