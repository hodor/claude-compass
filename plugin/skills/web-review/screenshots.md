# Screenshots

Details the web-review skill points to.

- Take every screenshot with `compass code`. It runs a short Python script against the Compass API, and the API holds the one shared headless browser.
- Write the call as one command: `compass code -c "from compassapi import shot; print(shot.take('<page.html or url>', '<out.png>'))"`.
- `shot.take(target, out, width=1400, height=900, wait_ms=300, full_page=False)` returns `Shot(path, started)`. `started` is true when the call started the browser and false when it reused the running one. The browser ends when the command ends, so take every shot of one job in one command.
- Never start Chrome, Edge or any other browser yourself. Never open a visible window.
- `shot.stop()` ends the shared browser before the command ends.
- List the API modules with `compass code --list`. Print the API folder with `compass code --where`, then read the module file you need.
- To screenshot one card of a built page, add `#<card id>` to the address, for example `<page>.html#slide-c-overview`. Each call of one command after the first reuses the one tab, and the page follows an address that changes after load, so two calls with different card names write two different pictures.
