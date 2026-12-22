Engine: lottie-web (the SVG renderer), global `lottie`. Write the animation as a Lottie JSON
object (`v`, `fr`, `ip`, `op`, `w`: 960, `h`: 540, `layers` with shape layers `ty: 4`, keyframed
transforms `ks` and text layers `ty: 5` with embedded `fonts` if you use text; plain shapes
`gr`, `rc`, `el`, `fl`, `st`, `tr` need no font), then
`lottie.loadAnimation({ container: COMPASS_MOUNT, renderer: "svg", loop: false, autoplay: false,
animationData: data })`. Drive it with `anim.play()`, `anim.pause()`,
`anim.goToAndPlay(0, true)` and `anim.goToAndStop(anim.totalFrames - 1, true)`. Ids: set the layer
name `nm` and `ln` to the `m-` id. Frame rate 30.
