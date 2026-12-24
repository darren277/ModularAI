# Incident comparison

Give ModularAI and a language model the same incidents and score each one's
first move. `incidents.json` holds made-up incidents. This page covers real ones.

## Record real incidents

~~~sh
python real_incidents.py new real     # start a folder called real
python real_incidents.py check real   # find mistakes, no Docker needed
python compare_incidents.py --data real --out real/results.json
~~~

Use one folder for each kind of problem, such as slow checkouts. The files open
in Excel or any text editor. See `template/` for filled-in examples.

**causes.csv** lists 2 to 8 possible causes with one fix each. The starting rows
are examples, so replace them. Write your estimates before looking through old
incidents, because the comparison tests those estimates.

| Column | Meaning |
|---|---|
| cause, fix | Short names. Use exactly the same names in incidents.csv |
| cost | Whole dollars to try the fix |
| share_percent | Your guess at how many of these incidents have this cause |
| works_percent | How often the fix works when this is the cause, from 1 to 99 |
| hours_to_start, hours_min, hours_max | Time before the work starts, then how long it takes |

**settings.csv** holds the dollar values and time limits for the whole folder.

**incidents.csv** has one row for each incident, oldest first.

| Column | Meaning |
|---|---|
| symptoms | What you knew at the start. Leave out anything learned later |
| ruled_out | Causes excluded before the first fix, separated by semicolons |
| true_cause | The confirmed cause, or unknown |
| first_fix, first_fix_worked | What you tried first, then yes, no or unknown |
| final_fix | What fixed it in the end, if the first fix did not |
| budget | Only if it differs from the default |
| date, notes | For you. The comparison ignores them |

Pick the main cause when there were several, and say so in the notes. Incidents
with an unknown cause are checked but not scored.

ModularAI only uses ruled_out and budget from each incident. A language model
also reads the symptoms. When nobody tried the right fix, its result is unknown,
so net value uses works_percent instead.

`--command` sends the symptoms to whichever model you choose, so leave out names,
credentials and customer details. Git ignores the `real` folder.
