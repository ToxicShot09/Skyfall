# Security

Skyfall controls a real mouse and keyboard and reads the screen, so security reports matter here.

## Reporting a problem

Please do not open a public issue. [Open a private report](https://github.com/ToxicShot09/skyfall/security/advisories/new) instead; only the maintainers can read it. Say what you found, how to reproduce it, and which system you were on. A made-up page that shows the problem is ideal; leave out real screenshots and personal details. You should hear back within a week.

Only the newest code on `main` gets fixes. To update, run the install command again.

## What counts

- A way for a web page, document or other on-screen text to make Skyfall take an action that should have needed approval, or to act inside an app it should refuse.
- A way for another program or another computer to send commands to the engine. It listens only on 127.0.0.1 and requires a token made at each launch.
- Anything that sends screen contents, audio or task text off the computer.
- A problem in the installers.

## Known limits, not vulnerabilities

These are stated in the README and are open for improvement in the ordinary way:

- The approval gate is a keyword check on what the model says it is doing, and it will miss things.
- A model that reads the screen can be misled by text on the screen.
- On Wayland, refusing to act in password managers depends on the app naming itself to the accessibility service.
