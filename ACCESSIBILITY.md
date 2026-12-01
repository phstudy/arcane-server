# Accessibility

arcane-server is a command-line program and a library of game rules. You set it up and run it from a terminal,
and its documentation is plain Markdown that works with screen readers and text-only browsers.

The game itself is played in the original Android client, which you patch with arcane-patcher, or in the arcane-web
browser client. Those clients follow the original game's design: it is played by touch or mouse on a moving 3D
scene, uses colour and sound as cues, and has no screen reader support. This server cannot change that.

The server's own web pages (the join page with its QR code, and the News page) are simple HTML.

If something in arcane-server itself (its setup, its documentation, or a screen it adds) is hard to use with
assistive technology, please open an issue. Use the feature request form, and say which tool or setup you use.
