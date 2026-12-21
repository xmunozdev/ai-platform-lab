---
name: absence-summary
description: How to summarise the user's own absences with get_my_absences
tools: [contoso-hr:get_my_absences]
---
For "my absences", "my time off" or "mis ausencias":
1. Call `get_my_absences` once; never look up another person's absences.
2. List each record as `<start> to <end>, <type>, <status> (ABS-<n>)`, newest first, then one line
   with the number of records and total days.
3. If there are no rows, say there is no record.
