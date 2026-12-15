"""Compare fitted broken components with reference dash cycles in feet.

All tolerances below are screening heuristics, never construction tolerances.
A cycle fit cannot establish marker presence, edition, speed or serviceability.
No interpolation, geometry editing, authorization or width selection occurs.
"""
from collections import Counter, defaultdict
from math import isfinite
from statistics import median

REFERENCES = (
    "https://ladot.lacity.org/sites/default/files/2023-02/mpp_531_02212023.pdf",
    "https://dot.ca.gov/-/media/dot-media/programs/safety-programs/documents/ca-mutcd/2026/2026-camutcd-2026-3a-a11y.pdf",
)
# Name, dash, minimum blank, maximum blank. White lane families are conditional
# even when the cadence matches. The general cycle has no assumed color.
CYCLES = (
    ("ca_8_9_9A", 7, 17, 17),
    ("ca_11_12_12A", 12, 36, 36),
    ("general_broken", 10, 30, 30),
    ("dotted_lane", 3, 9, 9),
    ("dotted_extension", 2, 2, 6),
)


def _strong(e):
    return (e.get("thin", {}).get("status") == "supported"
            and e.get("status") not in ("unresolved", "contradicted", "rejected")
            and "interrupted_support" not in e.get("flags", ()))


def _score(cycle, strokes, lengths, gaps, pitches):
    name, dash, lo, hi = cycle
    blank = min(hi, max(lo, median(pitches) - dash))
    period = dash + blank
    # Test one unseen member only for a credible double interval. Preserve
    # every observed stroke in the fit, including the first and last.
    multiples = [2 if abs(p - 2 * period) <= .20 * period else 1 for p in pitches]
    pitch_err = [p - n * period for p, n in zip(pitches, multiples)]
    gap_err = [g - (n * period - dash) for g, n in zip(gaps, multiples)]
    length_err = [length - dash for length in lengths]
    native = [min(2., max(.5, s.get("thin", {}).get("native_pixel_ft") or 1.))
              for s in strokes]
    # Weaker edge support reduces the ability of length to resolve harmonics.
    length_loss = [abs(err) / max(res, .24 * dash) * (1 if _strong(e) else .60)
                   for e, err, res in zip(strokes, length_err, native)]
    pitch_loss = [abs(x) / max(median(native), .11 * period) for x in pitch_err]
    gap_loss = [abs(x) / max(median(native), .15 * period) for x in gap_err]
    mean = lambda xs: sum(xs) / len(xs)
    loss = .42 * mean(length_loss) + .43 * mean(pitch_loss) + .15 * mean(gap_loss)
    loss += .25 * multiples.count(2) / len(pitches)
    passed = (loss <= 1 and max(pitch_loss) <= 1.6 and max(gap_loss) <= 1.8
              and max(abs(x) for x in length_err) <= max(1.4 * median(native), .38 * dash))
    return dict(name=name, dash_ft=dash, blank_ft=round(blank, 3), pitch_ft=round(period, 3),
                loss=round(loss, 4), compatible=passed, cycles=multiples,
                pitch_residual_ft=[round(x, 3) for x in pitch_err],
                gap_residual_ft=[round(x, 3) for x in gap_err],
                length_residual_ft=[round(x, 3) for x in length_err])


def _summary(strokes):
    lengths = [s.get("length_ft") for s in strokes]
    gaps = [s.get("gap_to_next_ft") for s in strokes[:-1]]
    indices = [s.get("stroke_index") for s in strokes]
    strong = sum(map(_strong, strokes))
    colors = sorted({s.get("color") or "unknown" for s in strokes})
    conflicts = []
    out = dict(status="unresolved", pattern_hypothesis=None,
               strokes=len(strokes), supported_strokes=strong, colors=colors,
               conflicts=conflicts, alternatives=[], references=list(REFERENCES),
               applicable_edition=None, markers_present=None, release_authorized=False)
    if len(strokes) < 3:
        conflicts.append("fewer_than_three_dashes")
    if (len(strokes) < 2 or indices != list(range(len(strokes)))
            or strokes[-1].get("gap_to_next_ft") is not None
            or any(not isinstance(x, (float, int)) or not isfinite(x) or x <= 0
                   for x in lengths + gaps)):
        conflicts.append("incomplete_sequence")
        return out
    pitches = [d + g for d, g in zip(lengths, gaps)]
    fits = sorted((_score(c, strokes, lengths, gaps, pitches) for c in CYCLES),
                  key=lambda f: f["loss"])
    best = fits[0]
    out.update(median_length_ft=round(median(lengths), 3),
               median_gap_ft=round(median(gaps), 3),
               median_pitch_ft=round(median(pitches), 3), alternatives=fits)
    if any(abs(p - 48) <= 4.8 for p in pitches):
        conflicts.append("48ft_or_two_24ft_cycles")
    if 2 in best["cycles"]:
        conflicts.append("possible_unseen_dash")
    if strong < 3:
        conflicts.append("insufficient_confirmed_edges")
    if any(s.get("status") in ("contradicted", "rejected") for s in strokes):
        conflicts.append("stroke_contradiction")
        out["status"] = "conflicted"
    elif best["compatible"]:
        out["pattern_hypothesis"] = best["name"]
        white_lane = best["name"].startswith("ca_")
        if white_lane and not set(colors) <= {"white", "white_candidate"}:
            conflicts.append("white_lane_color_unconfirmed")
        if white_lane and any(s.get("role") != "lane_boundary_candidate" for s in strokes):
            conflicts.append("lane_role_unconfirmed")
        if white_lane and any(c.startswith("yellow") for c in colors):
            conflicts.append("yellow_conflicts_with_white_lane")
            out["status"] = "conflicted"
        elif len(strokes) >= 3:
            ambiguous = any(f["compatible"] and f["loss"] - best["loss"] < .2
                            for f in fits[1:])
            if ambiguous:
                conflicts.append("competing_cycles")
            if strong < len(strokes):
                conflicts.append("weak_member")
            # Even a clean 12/36 series retains the half-period alternative.
            blocking = set(conflicts) - {"48ft_or_two_24ft_cycles"}
            out["status"] = "tentative" if blocking else "supported"
    else:
        conflicts.append("outside_reference_envelope")
        if len(strokes) >= 3 and strong == len(strokes) and all(
                max(xs) - min(xs) <= .24 * median(xs) for xs in (lengths, pitches)):
            out.update(status="nonstandard", pattern_hypothesis="nonstandard")
    return out


def classify(entities):
    """Return independent cadence records keyed by fitted longitudinal stroke ID.

    Pitch is distance along the fitted stroke plus its measured endpoint gap.
    Phase is relative to the first observed start, never a global station.
    """
    groups = defaultdict(list)
    for e in entities:
        if (e.get("family") == "longitudinal" and
                e.get("component_pattern", e.get("pattern")) == "broken"):
            groups[e["arm"], e["group"], e.get("component", 0)].append(e)
    results = {}
    for (arm, group, component), members in groups.items():
        members.sort(key=lambda s: s.get("stroke_index") or 0)
        summary = _summary(members)
        start = 0.
        fits = summary["alternatives"]
        period = fits[0]["pitch_ft"] if fits and fits[0]["compatible"] else None
        for i, e in enumerate(members):
            key = e["id"]
            if key in results:
                raise ValueError("Duplicate longitudinal stroke ID")
            length, gap = e.get("length_ft"), e.get("gap_to_next_ft")
            pitch = round(length + gap, 3) if fits and gap is not None else None
            phase = round((start + period / 2) % period - period / 2, 3) if period else None
            measures = dict(length_ft=length, gap_to_next_ft=gap, pitch_ft=pitch,
                            start_from_first_ft=round(start, 3) if fits else None,
                            phase_residual_ft=phase)
            results[key] = dict(summary, arm=arm, group=group, component=component,
                                pattern=e.get("pattern"), role=e.get("role"),
                                control_candidate=e.get("control_candidate"),
                                stroke_index=e.get("stroke_index"), measurements=measures)
            start += pitch or 0
    return results


def totals(rows):
    """Count groups at the component level so a long chain votes only once."""
    rows = list(rows.values() if hasattr(rows, "values") else rows)
    unique = {(r["arm"], r["group"], r["component"]): r for r in rows}
    return dict(strokes=len(rows), components=len(unique),
                by_status=dict(sorted(Counter(r["status"] for r in unique.values()).items())),
                by_hypothesis=dict(sorted(Counter(r["pattern_hypothesis"] or "none"
                                                  for r in unique.values()).items())))
