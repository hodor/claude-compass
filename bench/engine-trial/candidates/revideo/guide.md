Engine: Revideo. Globals `MC.core` and `MC.twod` as Motion Canvas has them (`Rect`, `Txt`,
`Circle`, `Line`, `Node`, `all`, `waitFor`, `createRef`, `easeInOutCubic`, `Vector2`, ...).
Write the scene as a generator function and pass it as
`CompassMotion.scene(function* (view) { ... })`: add nodes with `view.add(new Rect({ ... }))`,
animate with `yield* node.x(300, 1)`, run things together with `yield* all(...)`, and
`yield* waitFor(seconds)`. The scene is 960 by 540 with the origin at the centre of the view.
Give a node its `key` (`new Rect({ key: "m-box" })`) in place of an id. Do not call
`CompassMotion.register`.
