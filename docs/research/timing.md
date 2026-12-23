# Timing and pace

[Research index](README.md#findings) · [Comparison method](README.md#how-the-variants-were-compared)

<a id="finding-3"></a>
## 3. Timing against the actor

**Timing was the other gap.** Concise English at the clone's natural pace
ended well before the actor stopped on a large share of lines, and no check
flagged it: `qa.py fit` only warned about lines running long.

<a id="finding-7"></a>
## 7. Filling the actor’s time

**Filling the actor's time is what the listener heard most.** Re-rendering
takes at 0.8–1.25× so each ends where the actor stops cut the dead air
substantially, and cut the overruns too. The listener preferred the
variant with per-line references and fill over every other. They did not
prefer per-line references without fill over the plain dub. The rhythm of
the exchange — lines taking the time the actor takes, turns landing where
they did in the original — mattered at least as much as the acting. Most
re-timed lines were slowed, and many hit the 0.8× floor: the English was
written much shorter than the original speech.

<a id="finding-9"></a>
## 9. Predicting OmniVoice duration

**OmniVoice decides a take's length by rule.** Its length is the
reference's duration scaled by the weight of the English against the weight
of the reference's transcript, with a stretch for anything under 2 s (see
[directing/translate.md](../directing/translate.md#3-translate-and-time)). With per-line
references each line's own original enters the rule, so pace varies from
line to line. `qa.py fit` used to estimate lengths from each voice's average
rate on lines already rendered. That needs renders first, and it can't
follow per-line pace: on a new show's first parts, nine in ten of its
estimates were within 0.6 s, and they were biased long. Now it applies the
rule itself, to the reference each line will get: over about 1,000 takes,
typically within 0.2 s, nine in ten within 0.4 s, with no bias and no
renders needed. That is about as close as two takes of one line are.
Takes speak only about half of the stretch given to short lines. A take
asked for at another speed changes length by about speed^0.7, not in
proportion: slowed, the model often speaks at its own pace and leaves
silence that is trimmed. On the lines where slowing mattered most, it added
almost nothing. So `qa.py fit` flags `SHORT?` against the natural pace and
gives fill no credit. Before, it caught three of the lines that ended at the
0.8× floor on a new show's first render; now it catches thirteen of
seventeen.

<a id="finding-10"></a>
## 10. Window boundaries

**Windows written to end in pauses keep most lines on their own
reference.** When every window was ended in a pause while writing the
script, rather than snapped afterwards, about nine lines in ten passed the
window check on a dialogue-heavy show, against about seven in ten before.

<a id="finding-11"></a>
## 11. Predicting speed

**Choosing each line's speed from the prediction saves renders, not
timing.** On a third show, three parts of an ensemble scene (about 110
lines) were rendered twice from the same script, each in its own job. One
used the current fill: natural pace first, then re-timing. The other
rendered each new line at the speed the length prediction asked for, and
corrected afterwards by speed^0.7. The prediction put about two lines in
three within fill's tolerance on the first pass, where natural pace managed
about one in three. Fill passes re-rendered about half as many lines, and
the whole render made about 15% fewer takes. Everything measured on the
result was the same:
the distance between each take's end and the actor's, lines ending late,
`qa.py lines` flags, delivery, likeness and estimated quality. Wall time saved
little: the first pass dominates, and every run has fixed costs. It also
had a cost. Short takes vary so much from roll to roll that the speed^0.7
correction over-steered them. One short line swung from well under the
actor's time at 1.25× to far over it at 0.8×, and three times as many
lines ended at the 0.8× floor. So fill still
starts at natural pace; the prediction is a switch (`predict_speed`). Both
variants also stopped on lines still overflowing at 1.25×, sometimes by a
hundredth of a second, because fill never re-rendered a take already at
its fastest speed. Now such a take gets a fresh roll.

<a id="finding-15"></a>
## 15. IndexTTS speed control

**The American voice's loose timing was a dropped setting.** VoiceStudio
passed fill's speed to OmniVoice but not to IndexTTS, so a take fill asked
to slow down came back at natural pace: on the animated series, takes
asked for at 0.8 spoke no more slowly per character than takes at 1.0,
and only 55% of lines ended within 0.25 s of the actor. IndexTTS 2.5 has
its own control, a duration factor that sets the length of the take's
acoustic stage, so a take stretches exactly while its words and pitch stay
put. Speed now goes there, and each take carries a seed, so re-timing a
line keeps its performance instead of drawing a new one. On a feature
film rendered both ways from the same script (about 1,200 lines), one
fill pass then put 92% of the American takes within 0.25 s of where the
actor stops, against 80% for the clones (median distance 0.09 against
0.13 s), with half the overrun.
IndexTTS has no length rule to read, but its takes follow the pace of
the emotion reference: a take's length is about 0.33 s, plus 0.10 s per
English syllable, plus 0.44 s per second the actor speaks in the window.
Fitted on about 780 takes from two shows, that is typically within
0.2 s and nine in ten within 0.5 s, and a fit on either show predicts the
other about as well; the English alone predicts it worse (0.26 s, 0.68
s). With fill able to slow a take, `qa.py fit` flagged only 3 lines of the
film as too short for the American voice.
Most of the American voice's QA flags come from the conversion, not from
IndexTTS: on the film, 133 of 1,240 lines were flagged on the first
pass, and IndexTTS's own take said three in four of them correctly.
Converting the same take again fixed about half of those within three
tries (conversion samples noise, but the speech units it starts from are
fixed, so some garbles repeat); fresh takes and the odd accepted name
left 1% flagged after four rounds. The converter also now and then turns
the silence around a take into sound, a stray "and" before the line,
which once made a take longer than its window, so converted takes are now
silenced outside the original take's speech.

<a id="finding-25"></a>
## 25. Internal pauses

**Preserving a pause also requires phrases that fit.** Explicit placement of
complete generated phrases can retain a deliberate source beat that whole-line
fill does not represent. Correctly recognized words can nevertheless overrun
their individual slots. Preserve those failed outcomes; do not cut words or
silently move a following voice to call the timing valid. A listening context
may retain complete outputs with an equal, disclosed delay in both arms, but
that does not make them eligible production replacements. Segmentation also
changes generation context, so preference evaluates the strategy rather than
isolating silence duration. Listening feedback is pending.

<a id="finding-27"></a>
## 27. Quiet references

**A quiet-reference duration fix needs broader calibration.** Applying the
backend's input-level gain to the empirical duration predictor can recover
speech that silence removal otherwise misses in a quiet reference. It can
also overpredict ordinary examples. Selected quiet probes and a broader
prospective set did not support a blanket predictor change, so the existing
estimator remains. Review `SHORT?` against source words and deliberate
pauses, then check an actual take. Do not expand an already complete
translation merely to satisfy the prediction. The gained estimate still
bounds a first take: over one film's 494 kept takes it overpredicted a
little (mean -0.09 s), but no take ran more than 0.4 s past it, while 15
ran that far past the plain one. Three first takes overflowed and failed
their part's render, estimated at 2.7 to 3.2 s and said in 3.4 to 4.1 s; the
gained estimate put them within 0.3 s. So `guard_speed` now starts a line
fast enough to fit even at the gained estimate plus 0.3 s (19 in 20
natural-pace takes ran no further past it), while the flags from `qa.py fit` keep the
plain one. Replayed on those lines, it sped up 19 more first takes of 497
(fill re-times them) and left none over its room, against four before.
