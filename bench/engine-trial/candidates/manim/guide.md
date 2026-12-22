Engine: Manim Community 0.22 rendered to video. Write one Python file with
`from manim import *` and one scene class named `Animation(Scene)` whose `construct` plays the
steps in order, each about one second (`self.play(..., run_time=1)`), ending on the last step.
The frame is 16 by 9: use `config.background_color = "#11151c"` at the top of the file. Use
`Text`, `Rectangle`, `Circle`, `Arrow`, `RoundedRectangle`, `Line`, `VGroup`; do not use `Tex` or
`MathTex`. The contract above about scripts and `CompassMotion` does not apply: a rendered video
has no script; the page plays the video.
