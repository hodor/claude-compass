Engine: none. The browser's own Web Animations: build SVG (or HTML) elements with
`document.createElementNS`, animate them with `element.animate(keyframes, options)`, keep the
returned `Animation` objects, and drive them from the four controls (`animation.play()`,
`animation.pause()`, `animation.currentTime = 0`, `animation.finish()`). Use `fill: "both"` and
`delay` to stage the steps one after another. No library is loaded.
