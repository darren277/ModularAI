# Sales outreach comparison

Whom should a bank phone next? ModularAI, a simple rule and standard machine learning learn from the same
past calls, then choose among calls none of them has seen.

~~~sh
python compare_outreach.py        # about 3 minutes, no Docker, writes results.json
python live_check.py              # 40 contacts through the running stack, writes live_check.json
~~~

Needs numpy and scikit-learn 1.10 or later. Download the data (1 MB) into `data/bank.zip` first:

~~~powershell
curl.exe -L --create-dirs -o data/bank.zip https://archive.ics.uci.edu/static/public/222/bank+marketing.zip
~~~

Git ignores `data`. The records are 41,188 real calls by a Portuguese bank from 2008 to 2010, 11% of which
ended in a sale. Source: Moro, Rita and Cortez (2014), Bank Marketing, UCI Machine Learning Repository,
https://doi.org/10.24432/C5K306, CC BY 4.0. 12 exact repeats are dropped, and so is call duration, because
it is only known after the call.

## Result

ModularAI clearly beat the simple rule on randomly chosen unseen calls, but not standard machine learning.
On the calls that came next in time, nothing reliably beat the simple rule.

Share of all buyers reached by calling the best-ranked 20% of 8,000 unseen calls, picked at random.
Luck alone gives 20%.

| Past calls | Simple rule | ModularAI | Logistic regression | Random forest | Gradient boosting |
|---|---|---|---|---|---|
| 100 | 37% | 47% | 54% | 54% | 44% |
| 400 | 37% | 57% | 59% | 60% | 52% |
| 1,600 | 39% | 59% | 62% | 63% | 60% |
| 33,176 | 39% | 61% | 63% | 65% | 65% |

Profit per 1,000 people, calling whoever is expected to pay. **€5 a call and €50 a sale are assumptions.**
Calling everyone earns €537. `results.json` also has sales worth €25 and €100.

| Past calls | Simple rule | ModularAI | Logistic regression | Random forest | Gradient boosting |
|---|---|---|---|---|---|
| 100 | €896 | €1,718 | €2,041 | €1,977 | €1,549 |
| 400 | €902 | €2,232 | €2,266 | €2,202 | €1,957 |
| 1,600 | €984 | €2,342 | €2,351 | €2,360 | €2,314 |
| 33,176 | €1,147 | €2,467 | €2,457 | €2,571 | €2,583 |

The harder test learns from the latest calls and scores the next 2,000, at 17 points in time. ModularAI,
learning from 1,600 calls, reached 28% of buyers against 24% for the simple rule and 23% to 24% for standard
machine learning. It ranked people better than the simple rule at only 11 of the 17 points, so that lead
could be luck. It also expected 2.6 times as many sales as there were.

A likely reason for the gap is that much of what predicts a sale here is the date, such as interest rates and
the season, and that is the same for everyone on a given day. Facts about the date alone rank people almost
as well as all the findings together (0.763 against 0.783, where 0.5 is a coin toss and 1 is perfect).

## How each one works

- **Simple rule:** past buyers first, then anyone contacted in an earlier campaign, then the rest.
- **ModularAI:** a Bayesian network over 15 yes/no findings, with rates counted from past calls. Each finding
  may depend on one other. The service allows 16 variables, so this is its limit.
- **Standard machine learning:** three scikit-learn models that see the original 18 fields.

`results.json` also scores ModularAI with unlinked findings, as in the medical demo, and logistic regression on
the same 15 findings. The unlinked version expected about 1.6 times too many sales. The logistic regression did
about as well as ModularAI. The linked version was chosen on practice calls, before scoring the 8,000.

## Tracing a choice

`live_check.py` sent 40 unseen contacts through the services. All 40 choices matched the script, and each
one's chance could be worked out again from what the workspace had saved. A trace shows how much each finding
raised or lowered the odds. Logistic regression can be explained in much the same way, so what ModularAI adds
is the saved record. The workspace cannot yet pass this kind of belief to the decision service by itself, so
the script does that step and stores the linked plan.

## Limits

- The cut points for the findings were written by someone who already knew this dataset, which may flatter
  ModularAI and the logistic regression that shares them.
- Every record is a person the bank did call, so this cannot show who else it should have called.
- One bank, one product, and years that include a financial crisis.
