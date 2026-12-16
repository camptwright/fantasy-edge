# Served fantasy decisions and NBA evidence

Implemented October 28, 2026. These changes do not alter NFL serving weights
or the existing prediction/capture cohort. The eligible provider/v2 blend
still follows the October 15 owner override; an override is not qualification.

## Chronological fantasy evaluation

`position_weight_candidate` now trains on earlier season/weeks only and
evaluates each later week after at least two training weeks. Its historical
outcomes may contain later corrections, so the expanding-window result is
explicitly retrospective. The previous leave-one-week-out research remains
in archived reports; it is not silently relabeled prospective.

The separate `served-decision-forecasts` archive captures each valid published
decision alongside its frozen provider projection, actual component version,
scoring contract, fixed serving weight, publication generation and override
provenance. It stores the final published decision number rather than
reconstructing that number from independently captured component forecasts.
Provider-only fallbacks are distinguished from blended decisions. Sleeper
and ESPN results are graded separately using their existing scoring-bound
result eligibility rules.

After two earlier graded weeks are available for the same league/model/recipe,
the capture job can freeze an unpromoted position-weight candidate before a
subsequent kickoff. It retains the training-report digest and actual weight;
future observations cannot replace the first capture. Candidate records and
actual served records form separate report cohorts.

## NBA reports and minutes scenarios

The primary source is the [official NBA injury-report page](https://official.nba.com/nba-injury-report-2026-27-season/).
It links timestamped PDF revisions with game date/time, matchup, team, player,
participation status and reason. Collection uses two public requests per
refresh and a 15-minute archive cache. PDF bytes and their SHA-256 digest are
retained; the report's own timestamp must agree with the linked revision.
Poppler `pdftotext -layout` is required in the worker image.

Binding requires one exact event date/matchup, a matching team and one player
on that current team after deterministic name normalization. Explicit NBA to
ESPN abbreviation aliases cover GS/GSW, NO/NOP, NY/NYK, SA/SAS, UTAH/UTA and
WSH/WAS. Unresolved or ambiguous identities remain unresolved. A team marked
NOT YET SUBMITTED and a missing player report never imply health.

The board shows dated official evidence, observed historical starting roles,
and conditional minutes sensitivities. Reduced/expanded minutes are stated
assumptions with a constant per-minute rate, not estimated injury-return or
new-starter probabilities. OUT, DOUBTFUL and conflicting official reports
carry an availability hold. The NBA model remains research.

## Exact captures and correction-aware grading

`nba-prop-forecasts-v2` stores exact unrounded means/probabilities, the loaded
artifact fingerprint and semantic model identity, actual quote IDs/prices,
quote observation times, a full-precision no-vig baseline, rule-binding hashes,
official availability evidence and scenario assumptions. It captures inside
90 minutes of tip. Original `nba-prop-forecasts` records remain unchanged and
are not retroactively rebound to a current model or quote.

The grader batches game/stat/correction reads and appends a new content-addressed
grade revision when results change. Final stats with pending corrections are
withheld. Missing participation stays missing; explicit zero minutes is DNP,
not a zero-stat loss. Push observations are separate. Integer-line probability
calibration is withheld while this continuous distribution has no push-mass
estimate. Half-line Brier comparisons use the real archived bookmaker lines,
grouped by stat, projected-minutes tier and model version.

Current quotes do not establish verified sportsbook product/jurisdiction/rule
contracts. Captures retain this gap explicitly through `settlement_binding`;
stat/Brier observations are research, not verified financial settlement or CLV.

## Automation and presentation

- `fantasy.capture_served_decisions`: every 15 minutes; immutable captures,
  separate from historical grading and without replaceable-publication expiry.
- `fantasy.grade_served_decisions`: every 30 minutes; research evaluation queue.
- `fantasy.archive_nba_official_availability`: every 15 minutes; public source
  collection, isolated from the serving publication worker.
- `fantasy.nba_prop_evidence`: every 30 minutes; research evaluation queue.

Authenticated, read-only `/api/v2/fantasy/research-evidence` exposes small latest
summaries on production and preview. The Research page distinguishes actual
served comparisons, frozen research candidates, older versions and the owner
override; raw player-level forecast rows are not included in this response.
