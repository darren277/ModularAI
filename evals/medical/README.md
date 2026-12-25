# Diagnosis comparison on synthetic patients

**Research demo only. Do not use it for real patients.**

ModularAI and a language model question the same synthetic patients, who all
complain of shortness of breath and have one of 8 conditions. Each side sees the
age and sex, asks up to 4 yes/no questions from the same list of 32, and names the
likeliest condition after every answer.

~~~sh
python compare_patients.py --offline               # every test patient, no Docker
python compare_patients.py --command "claude -p"   # both sides, first 40 patients
~~~

The second command needs the full local stack and makes about 450 model calls, 3 at a time.

| Group | Symptom rates it uses |
|---|---|
| ModularAI, DDXPlus rates | Counted from separate DDXPlus patients |
| ModularAI, the model's rates | A table the model wrote from its own knowledge |
| Model, own knowledge | None, only the starting odds |
| Model, given DDXPlus rates | The same table as the first group |

## How ModularAI does it

Each answer updates an exact Bayesian network in the existing Julia service. Exactly
one condition is present, so three yes/no bits name it and every finding depends on
those bits. That fits the service's limit of 16 variables with age and 4 answers.

The next question is the one expected to leave the least uncertainty. The script works
this out, because no ModularAI service does it yet. Every step goes through the
workspace, so each belief is saved with a link to the evidence behind it.

## How many past patients it needs

~~~sh
python learning_curve.py   # offline, about 10 seconds, needs results.json
~~~

This learns the starting odds and symptom rates from 0 to 1,600 synthetic patients, then
diagnoses 1,681 others, over 40 random splits. It also tries starting from the model's
table in `results.json`, and a messy version where 1 answer in 10 is wrong.
Results go to `learning_curve.json`.

## Reading patients' own words

~~~sh
python make_replies.py --command "claude -p"   # writes replies.json, about 16 model calls
python read_replies.py                         # Qwen reads them, needs the language service
python read_replies.py --saved                 # same scoring from the saved readings, no Docker
~~~

A stronger model wrote 512 invented replies, half plain and half roundabout. The local Qwen
0.5B model decides whether each means yes or no. A quarter choose the prompt and cutoff, and
the rest are scored. Every test patient then answers with scored replies, and ModularAI sees
only Qwen's readings. The replies are written by a model, so real patients may be harder to read.

### Comparing models on new replies

~~~sh
python make_replies.py --command "claude -p" --out replies_new.json --avoid replies.json
python compare_readers.py --read "Qwen 0.5B"   # the stack's own model, several minutes
python compare_readers.py                      # compare the saved readings, no Docker
~~~

`--host` reads with another llama.cpp server on the `modularai_default` network. Each model
picks its prompt on the older replies, and the cutoff and ask-again rule were fixed before
the new replies were read. `readers.json` holds the readings.

## Limits

- Findings are treated as independent once the condition is known.
- DDXPlus comes from a medical knowledge base, and its patients follow simple rules.
  Doing well here does not show that anything works on real patients.
- Every DDXPlus pneumonia patient has a rash, so the rash questions are left out.
- Sex is shown to the model but ModularAI ignores it. It is close to even in all 8 conditions.
- Every patient has one of the 8 conditions. Real patients may have something else, or two at once.

## Data

`patients.json` is derived from [DDXPlus (English)](https://doi.org/10.6084/m9.figshare.22687585)
by Fansi Tchango, Goel, Wen, Martel and Ghosn, which its authors
[release under CC-BY](https://github.com/mila-iqia/ddxplus). It keeps 8 conditions, 32 questions,
age and sex. To rebuild it, download the evidence, validation and test files and run
`python make_patients.py FOLDER`.

## Picking up symptoms from the first message

~~~sh
python make_openings.py --command "claude -p"           # writes openings.json, 24 model calls
python make_openings.py --command "claude -p" --fresh   # 80 more in openings_new.json, 16 calls
python read_openings.py                                 # scores the fresh ones, needs the full stack
~~~

The model writes first messages that give an age, breathlessness and up to 4 other facts,
then a second request marks what each message settles. Of the first 120, 40 set how
symptoms are read and 80 were then used to fix how casual wording is understood, so only
the fresh 80 are a clean score. The messages are written by a model, so real patients may
be harder to read.

## Correcting one answer

~~~sh
python make_corrections.py --command "claude -p"           # writes corrections.json, 34 model calls
python make_corrections.py --command "claude -p" --fresh   # 70 more in corrections_new.json, 14 calls
python read_corrections.py                                  # scores the fresh ones, needs the full stack
~~~

Each case is an interview part way through with one or two wrong answers on record, and a
message that corrects them. A second request marks what each message changes, and the score
uses that. The first 170 set how corrections are read, along with ordinary replies, so only
the fresh 70 are a clean score. medical_demo.py --patients 40 also counts ordinary replies
that were taken for corrections.
