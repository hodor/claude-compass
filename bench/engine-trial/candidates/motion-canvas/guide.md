Engine: Motion Canvas. Globals `MC.core` (`all`, `any`, `chain`, `waitFor`, `createRef`,
`easeInOutCubic`, `Vector2`, ...) and `MC.twod` (`Rect`, `Txt`, `Circle`, `Line`, `Node`, ...).
Do not write the animation as a script that mounts anything. Instead write the scene as a
generator function and pass it as `CompassMotion.scene(function* (view) { ... })`: add nodes with
`view.add(new Rect({ ... }))`, animate with `yield* node.x(300, 1)`, run things together with
`yield* all(...)`, and `yield* waitFor(seconds)`. The scene is 960 by 540 with the origin at the
centre of the view. Give a node its `key` (`new Rect({ key: "m-box" })`) in place of an id. Do
not call `CompassMotion.register`.
