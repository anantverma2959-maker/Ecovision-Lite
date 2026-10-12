"""Optional Manim animations for EcoVision Lite.

Manim is deliberately isolated in this module: nothing in the API imports it,
so the backend runs fine on machines without Manim installed.

Two animations are provided because they add explanatory value beyond what an
interactive dashboard chart shows:

* ``AqiTrendScene``            — animates the AQI trend line together with the
                                 exact trend rule/threshold the backend used.
* ``LocationComparisonScene``  — grows a bar chart comparing location averages.

Render instructions (from the project root):

    # install once (needs ffmpeg + cairo/pango on the system)
    pip install manim

    # both scenes, medium quality (720p)
    python -m backend.tools.render_animations

    # or call manim directly
    manim -qm backend/manim_scenes.py AqiTrendScene
    manim -qm backend/manim_scenes.py LocationComparisonScene

Output lands in media/videos/... as .mp4 files.

Environment overrides:

    ECOVISION_ANIM_DATASET=sim_lakeside_2025   # dataset id to animate
    ECOVISION_ANIM_METRIC=temperature_c         # metric for the trend scene

IMPORTANT: scenes render whatever dataset is selected — if it is registered
as "simulated", the title says so. Fictional readings are never presented as
real measurements.
"""

from __future__ import annotations

import os

from manim import (  # type: ignore[import-not-found]
    Axes,
    BLUE,
    Create,
    DOWN,
    FadeIn,
    GREEN,
    GREY,
    GrowFromEdge,
    Line,
    RED,
    Rectangle,
    Scene,
    Text,
    Transform,
    UP,
    VGroup,
    WHITE,
    YELLOW,
)

from backend import analysis, datasets

DATASET_ID = os.environ.get("ECOVISION_ANIM_DATASET", "sim_city_2025")
TREND_METRIC = os.environ.get("ECOVISION_ANIM_METRIC", "aqi")

DIRECTION_COLORS = {"rising": RED, "falling": GREEN, "stable": BLUE}


def _load():
    """Load the dataset and pick a metric that actually has data."""
    loaded = datasets.load_dataset(DATASET_ID)
    if loaded.df.empty:
        raise SystemExit(
            f"Dataset {DATASET_ID!r} has no usable records to animate."
        )
    metric = TREND_METRIC
    if metric not in analysis.METRICS:
        metric = "aqi"
    if loaded.df[metric].dropna().empty:
        metric = next(
            m for m in analysis.METRICS if not loaded.df[m].dropna().empty
        )
    return loaded, metric


def _source_badge(loaded) -> Text:
    """Visible label so simulated data is never mistaken for real data."""
    label = "SIMULATED — FICTIONAL DATA" if loaded.kind == "simulated" else "REAL MEASUREMENTS"
    return Text(label, font_size=20, color=YELLOW if loaded.kind == "simulated" else WHITE)


class AqiTrendScene(Scene):
    """Animated trend line + the exact threshold rule used by the backend."""

    def construct(self) -> None:
        loaded, metric = _load()
        label = analysis.METRIC_LABELS[metric]
        trend = analysis.detect_trend(loaded.df, metric)

        title = Text(f"{label} trend — {loaded.name}", font_size=28)
        badge = _source_badge(loaded).next_to(title, direction=DOWN)
        self.play(FadeIn(title), FadeIn(badge))

        frame = loaded.df[["timestamp", metric]].dropna().sort_values("timestamp")
        values = frame[metric].tolist()
        n = len(values)

        if n < 2:
            notice = Text(
                "Not enough readings in this dataset to draw a trend.",
                font_size=26,
            ).next_to(badge, direction=DOWN, buff=0.5)
            self.play(FadeIn(notice))
            self.wait(3)
            return

        low, high = min(values), max(values)
        padding = max((high - low) * 0.1, 1e-3)

        axes = Axes(
            x_range=[0, n - 1, max((n - 1) // 5, 1)],
            y_range=[low - padding, high + padding],
            x_length=10,
            y_length=4.5,
            axis_config={"color": GREY},
        ).to_edge(DOWN, buff=0.6)
        graph = axes.plot(
            lambda index: values[int(round(index))],
            x_range=[0, n - 1],
            color=DIRECTION_COLORS.get(trend["direction"], BLUE),
        )
        self.play(Create(axes), Create(graph))

        if trend["direction"] != "insufficient_data":
            caption = Text(
                f"{trend['direction'].upper()}: "
                f"{trend['first_segment_mean']} → {trend['last_segment_mean']} "
                f"({trend['absolute_change']:+} {trend['threshold_unit']})",
                font_size=24,
                color=DIRECTION_COLORS.get(trend["direction"], BLUE),
            )
        else:
            caption = Text(trend.get("detail", "Not enough data"), font_size=24)
        caption.next_to(title, direction=DOWN, buff=0.5)

        rule = Text(
            f"Rule: {trend['rule']}", font_size=18, color=GREY, line_spacing=4
        ).to_edge(DOWN, buff=0.15)
        rule.scale_to_fit_width(12)

        self.play(Transform(badge, caption))
        self.play(FadeIn(rule))
        self.wait(3)


class LocationComparisonScene(Scene):
    """Bar chart comparing per-location averages of one metric."""

    def construct(self) -> None:
        loaded, metric = _load()
        comparison = analysis.compare_locations(loaded.df, metric)
        label = analysis.METRIC_LABELS[metric]

        title = Text(
            f"{label} by location — {loaded.name}", font_size=28
        )
        badge = _source_badge(loaded).next_to(title, direction=DOWN)
        self.play(FadeIn(title), FadeIn(badge))

        groups = [g for g in comparison["groups"] if g["mean"] is not None]
        if len(groups) < 2:
            notice = Text(
                "This dataset covers a single location — nothing to compare.",
                font_size=26,
            ).next_to(badge, direction=DOWN, buff=0.5)
            self.play(FadeIn(notice))
            self.wait(3)
            return

        values = [g["mean"] for g in groups]

        # Plain rectangles + Text instead of manim's BarChart: BarChart labels
        # its axes with MathTex, which would require a full LaTeX installation.
        colors = [BLUE, YELLOW, GREEN, RED]
        max_value = max(values)
        base_y, bar_width, gap = -2.0, 1.4, 0.7
        start_x = -(len(values) - 1) * (bar_width + gap) / 2

        bars = VGroup()
        value_labels = VGroup()
        name_labels = VGroup()
        for index, group in enumerate(groups):
            height = 0.4 + 3.0 * (group["mean"] / max_value)
            x = start_x + index * (bar_width + gap)
            bar = Rectangle(
                width=bar_width,
                height=height,
                fill_color=colors[index % len(colors)],
                fill_opacity=0.75,
                stroke_width=0,
            ).move_to([x, base_y + height / 2, 0])
            bars.add(bar)
            value_labels.add(
                Text(str(group["mean"]), font_size=22).next_to(bar, UP, buff=0.15)
            )
            name_labels.add(
                Text(group["location"], font_size=18).next_to(bar, DOWN, buff=0.2)
            )

        left = start_x - bar_width / 2 - gap / 2
        right = start_x + (len(values) - 1) * (bar_width + gap) + bar_width / 2 + gap / 2
        baseline = Line([left, base_y, 0], [right, base_y, 0], color=GREY)

        self.play(Create(baseline))
        self.play(*[GrowFromEdge(bar, DOWN) for bar in bars])
        self.play(FadeIn(value_labels), FadeIn(name_labels))

        difference = Text(
            f"Largest average difference: {comparison['max_mean_difference']}",
            font_size=24,
        ).to_edge(UP, buff=1.4)
        note = Text(
            "Difference of averages — descriptive only, no cause implied.",
            font_size=18,
            color=GREY,
        ).to_edge(DOWN, buff=0.3)
        self.play(FadeIn(difference), FadeIn(note))
        self.wait(3)
