# Rules extracted once, applied locally

Can a large model turn a rule text into yes/no conditions and logic once, so that later questions need no large model?
Tested on 40 rule texts and 200 cases from the public [ShARC](https://sharc-data.github.io/data.html) test set
(government rules, CC BY-SA 3.0, which also covers `cases.json`). The models may have seen ShARC in training.

Each condition carries the words of the text it came from. A program combines the conditions, so every answer
can be traced. Something still has to read each person's story to settle the conditions: here the local Qwen 1.5B,
or Claude Sonnet as a stronger reader.

## Result, 25 December 2026

| | Right |
| --- | --- |
| Haiku reads the text for each case | 82.5% |
| Local Qwen reads the text for each case | 71.0% |
| Rules, Sonnet reads the case | 64.5% to 66.0% |
| Rules, local Qwen reads the case | 53.0% to 57.0% |
| Always answering yes | 55.0% |

It failed both conditions set beforehand (see the top of `rules_eval.py`).

- **Extractor:** Haiku was as good as Sonnet and Opus within the margin of error, at about $0.0008 per text.
- **Missing facts:** the test counted a fact the story leaves open as no. That hit 42% to 46% of cases. In the cases
  the story settled, the rules were 90% to 91% right, and Haiku reading the text was 91% to 93% right on the same ones.
  This was looked at after the results, and those cases are easier.
- **Local reading:** Qwen agreed with Sonnet on 74% of the facts a story settles.
- **Tracing:** all 521 quotes appear in the texts, ignoring punctuation. That does not prove the logic is right.
- **Repeats:** Haiku changed 10 of 100 answers on a second run. Qwen changed 11 of 400 fact readings and 2 of 100
  answers from the text. Asked one at a time with prompt caching off, 50 readings, including those 11, came back
  identical twice. The logic itself never varies.
- **Noise:** some ShARC labels contradict their own rule text, so nothing could score 100%.
- The question was known when the rules were written, and the right text was given. Finding the text was not tested.

## Follow-up: every asked fact known

`known_facts.py` gives the rules ShARC's own questions and answers instead of a story: 150 answer paths for the same texts.
A path stays open when the rule needs a fact ShARC never supplied.

| Rules by | Settled | Right when settled | Haiku reading the text, same paths |
| --- | --- | --- | --- |
| Haiku | 90 of 150 | 92.2% (86% to 98%) | 84.4% |
| Sonnet | 88 of 150 | 93.2% (86% to 99%) | 85.2% |
| Opus | 85 of 150 | 94.1% (87% to 99%) | 85.9% |

Accuracy passed the 90% mark, but the rules settled only 60% of paths and 80% was required, so the check is inconclusive.
The extracted rules often ask for more than ShARC does, such as whether enough National Insurance was paid.
`python known_facts.py score --misses Haiku` lists the seven mistakes, and `--misses open` the open paths. In at least three of
the seven, the ShARC answer contradicts its own text.

## Run it

Put `sharc1-official.zip` in `data/` as `sharc.zip`. `python rules_eval.py score` needs no models or data.
The other steps are listed at the top of the script. `extract` and `read` made 220 Claude calls ($2.03 at list
prices), and `local` takes about 25 minutes. The follow-up made 80 more ($0.63).
Delete `results.json` to start again.
