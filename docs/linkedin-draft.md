# LinkedIn Release Plan — Christmas Eve (Dec 24, 2026)

**Winning concept (`C + E` Hybrid): The Uncut Bare-Wood Mute Test**
Closes the loop on the Dec 7, 2026 teaser post (*"creative hack of the day! trackpad drum solo up next on my mbp!"*) 17 days later with one uncut, skeptic-proof phone clip that combines a folded-towel-to-bare-wood soundboard reveal and a real-time two-finger glass choke.

---

## 1. Video Shot Plan (~25s Uncut 9:16 Vertical Take)

- **Song & exact command:** *Carol of the Bells* (public domain — recognizable in two seconds, zero Content ID friction):
  ```bash
  ./trackpad-drum-solo play carol-of-the-bells --external --no-voice --slate 5 --require-muted
  ```
  *(Head-trim the 5-second countdown in Photos so the chimes start on frame 1.)*
- **Framing:** Single completely uncut 9:16 vertical phone shot on a bare wooden desk, with a thick folded towel (or desk mat) placed on one side. Keep the Mac screen visible behind the USB-C external Magic Trackpad showing the muted volume icon and the terminal's green `SPEAKERS MUTED` badge.
- **Choreography (no cuts, ~25 seconds total):**
  - `0:00–0:05`: Trackpad sits on the folded towel, hands visibly off the glass. Quiet, muffled chimes start immediately.
  - `0:06–0:13`: Pick up the trackpad and slide it straight onto the bare wooden desk — instant acoustic jump as the tabletop acts like a soundboard. Pull both hands away.
  - `0:14–0:16`: Gently lay two fingertips flat on the center of the glass for ~1.5–2 seconds — the chimes instantly drop to a muffled whisper.
  - `0:16–0:25`: Lift your hand completely away — the chimes ring right back out loud and clear through the big phrase.
- **On-screen captions for muted autoplay:**
  - `0:00–0:05`: `Speakers are off. Unmute to hear my trackpad play Carol of the Bells.`
  - `0:06–0:13`: `Folded towel -> bare wood. Watch the desk become the speaker.`
  - `0:14–0:18`: `Two fingers on the glass = instant mute. Lift off = bells come back.`
  - `0:19–0:25`: `One uncut take. Just the trackpad click motor.`
- **Shoot effort:** ~8–10 minutes (one uncut phone take + 5-second head trim + 4 text overlays). Props: USB-C Magic Trackpad, bare wooden desk, folded towel/mat, phone.

---

## 2. Exact Ready-to-Paste LinkedIn Post Copy

Back on Dec 7, I saw Sanyam Verma's clip of Cody Collier's os6/nospeaker project and dared myself to build a trackpad drum solo. Seventeen days later, here is one uncut take on Christmas Eve morning: speakers muted on screen, trackpad moved from a folded towel onto bare wood so the desk turns into a soundboard, and a quick two-finger tap halfway through that physically muffles the chimes in real time before I lift my hand and let them ring back out.

Live testing so far has been only on a USB-C external Magic Trackpad using its built-in click vibration motor (the same open-source build works on MacBook Pro trackpads too). Because small glass barely moves deep bass, the rock covers I tried first sounded thin and got cut. What actually rings out clear off bare wood are Blue Man Group-style PVC pipes plus holiday bells like "Carol of the Bells" and "Jingle Bells".

Plain code owns all the timing and motor cool-down limits so the hardware stays safe, and I used Antigravity (agy) with Gemini 4 Neon to draft patterns and listen to a speaker preview before vibrating anything. Link to try an interactive trackpad simulator right in your browser (plus the repo and a 3-minute story) is in the first comment. Happy Christmas Eve. Views are my own.

---

## 3. Posting Move (Dec 24, 2026)

- **Upload format:** Native 9:16 vertical video upload (keep external links out of the main post body; 0 hashtags; `@` tag Sanyam Verma and Cody Collier in the post if their profiles resolve).
- **Timing:** Thursday, Dec 24, **8:15–8:45 AM local time**.
- **First comment (post within 60 seconds):**

  No Mac? Try the interactive trackpad simulator right in your browser, including the towel-vs-wood switch and hold-to-mute glass, alongside the 3-minute plain-English write-up:
  https://nicklosier.com/trackpad-drum-solo

  Open-source repo (Carol of the Bells, Jingle Bells, Silver Bells, and the Blue Man Group-style PVC groove, plus a normal speaker preview mode):
  https://github.com/n0012/trackpad-drum-solo

  If you run it live on a Mac tonight, bare wood only (desk mats eat half the volume).

- **1-line reply on the original Dec 7 teaser post (drop right after publishing):**

  Update: took 17 days, ditched the rock covers, and turned a muted trackpad into Christmas bells on bare wood -> [LINK TO NEW POST]

---

## 4. Optional Alternate / Encore: *Silver Bells*

```bash
./trackpad-drum-solo play silver-bells --external --no-voice --slate 5 --require-muted
```

*Note:* *Silver Bells* (1950) is still under copyright, so *Carol of the Bells* or *Jingle Bells* (both public domain) is the cleanest choice for the main public video, while *Silver Bells* is a fun optional take or local encore (and also opens locally in the browser demo via the `Load .json` button on `presets/silver-bells.json`).

---

*Views are my own and do not represent any employer.*
