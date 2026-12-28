# Draft: built it, stopped using it, found out why

**State: the reasons are found, the fix is not finished** (#491 is open).

**What happened.** Lists, inventory and memory in the Mini App stood unused.

**Why** (read from the code, #491): after any write the screen disappeared and showed «loading»; a new task did not appear
in the list; an edit was not visible; the «back» gesture switched the whole app under an open card; most tappable things
had no pressed state.

**What was chosen.** A change is visible at once, with «saving / saved / retry»; shown data is never replaced by a loading
label; one source of data for all screens; real buttons; scenario tests in a real browser at two widths.

**Rejected.** New layouts first: the screens were not the reason. Separate forms for each type of record.

**Numbers.** Not measured: there was no usage counter before, so «stood unused» is the owner's own account, and there is no
«after» yet.

## For the owner

Say in your words what you stopped using and for how long; the code shows the causes, not your behaviour.
