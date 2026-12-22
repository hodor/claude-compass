Engine: Theatre.js core, global `Theatre` (`Theatre.getProject`, `Theatre.types`). No studio is
loaded, so keyframes come from the project state object you write by hand and pass as
`Theatre.getProject("name", { state })`, with a sheet, an object whose props you animate, and
`sheet.sequence` (`play({ iterationCount: 1, range: [0, end] })`, `pause()`, `position`).
Build the SVG or HTML elements yourself and update them from `object.onValuesChange`. Wait for
`project.ready` before the first draw.
