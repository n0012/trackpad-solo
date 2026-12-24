# Playing Drums and Holiday Bells on a Muted Trackpad

*A 3-minute story about turning a vibrating piece of glass into Blue Man Group pipes and Christmas bells.*

---

A couple weeks ago I saw [Sanyam Verma](https://in.linkedin.com/in/sanyam-verma)'s LinkedIn clip of Cody Collier's [`os6/nospeaker`](https://github.com/os6/nospeaker), a clever hack that makes an Apple trackpad play sound even when the computer's speakers are completely muted. I reposted it with a quick dare to myself: *"creative hack of the day! trackpad drum solo up next on my mbp!"*

I play a Roland TD-17 electronic drum kit at home, so my first thought wasn't humming synths or robot voices. I wanted to know if a trackpad could actually hold a drum groove. One evening and a December detour into holiday bells later, the code is open source at [`github.com/n0012/trackpad-drum-solo`](https://github.com/n0012/trackpad-drum-solo).

> **[INSERT: Single-take video of the muted trackpad playing live (speakers muted on screen, hands off the glass, bare wooden desk audio).]**

No Mac nearby? Try the interactive browser preview below, including the bare-wood versus folded-towel switch and hold-to-mute glass.

One quick note on hardware: all my live testing so far ran on an Apple Silicon Mac with a USB-C external Magic Trackpad sitting bare on a wooden desk. The same build works on built-in MacBook Pro trackpads too, though prototyping on an external trackpad felt a lot less nerve-racking.

## Why PVC pipes and holiday bells?

A modern Apple trackpad doesn't actually click. It's a solid sheet of glass with a tiny vibration motor underneath that fakes the feeling of a button press. Vibrate that glass fast enough and it turns into a miniature speaker.

The catch is physics. A small piece of glass moves almost no deep bass, so trying to fake a big rock kick drum sounds thin and buzzy. Midrange notes, though, ring surprisingly loud and clear off the tabletop.

I actually tried a few rock songs first and quickly dropped them from the repo; fast rock covers just sounded thin and awkward on vibrating glass. What sounded great in that sweet spot were Blue Man Group-style pitched PVC pipes paired with crisp, uncluttered percussion (a quick microphone calibration sweep can even map your specific trackpad's loudest notes), plus bright holiday tubular bells. *Carol of the Bells*, *Jingle Bells*, and *Silver Bells* all leave natural breathing room between strikes and are recognizable within two seconds.

## Keeping the hardware safe

Earlier this year I built [`reachy-beat-robots`](https://huggingface.co/spaces/n0012/reachy-beat-robots) so a desktop Reachy Mini robot could dance to Kraftwerk and Daft Punk. During an early test, an over-enthusiastic outro literally walked the robot right off my desk.

Trackpads have their own risk: a user on [`os6/nospeaker` Issue #15](https://github.com/os6/nospeaker/issues/15) ran full-volume demos back-to-back and permanently fried a MacBook Air's click motor. So before playing a single note, I capped the volume, built in automatic cool-down breaks and a live heat limiter, and added a normal speaker preview mode so you can audition new tracks without wearing out the glass.

## Letting Gemini 4 Neon draft and listen first

Hand-writing 24 bars of drum patterns gets tedious fast. To speed that up, I wired Antigravity (`agy`) with **Gemini 4 Neon** into a simple creative loop. One pass drafts a new groove, regular code checks the timing and hardware safety limits, the app renders a plain audio file that sounds like the trackpad, and a second Gemini 4 Neon pass listens to that audio and suggests fixes before anything ever vibrates. Regular code still owns all the timing and motor safety.

> **[INSERT (optional): Quick note from a live Gemini 4 Neon compose-and-review run.]**

## Try it on bare wood

Two practical tips if you run it yourself: take the trackpad off any desk mat (pads soak up half the sound; bare wood turns the whole desk into a soundboard), and keep your hands completely off the glass.

```bash
git clone https://github.com/n0012/trackpad-drum-solo.git && cd trackpad-drum-solo
./build.sh
./trackpad-drum-solo play carol-of-the-bells --preview
./trackpad-drum-solo play carol-of-the-bells --external --require-muted
```

If you want the audio math, synthesis details, and safety code, everything is documented in the [GitHub README](https://github.com/n0012/trackpad-drum-solo).

Built on Cody Collier's [`os6/nospeaker`](https://github.com/os6/nospeaker) (MIT), sparked by [Sanyam Verma](https://in.linkedin.com/in/sanyam-verma), and borrowing the safety habits from [`reachy-beat-robots`](https://huggingface.co/spaces/n0012/reachy-beat-robots) / [Pollen Robotics](https://github.com/pollen-robotics/reachy_mini).

---

*MIT Licensed · [github.com/n0012/trackpad-drum-solo](https://github.com/n0012/trackpad-drum-solo) · Views are my own and do not represent any employer.*
