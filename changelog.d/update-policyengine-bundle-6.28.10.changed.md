Update the PolicyEngine bundle to 6.28.10.

policyengine-uk 3.12.3, which it pins, takes its nine Universal Credit reclaim variables (`uc_reclaim_earnings` and the others) for one calendar month at a time, written as YYYY-MM, and refuses any other period, even when a value is only requested. `/calculate-full`, which adds every variable a household lacks for the household's year, now leaves those nine out, so full UK calculations don't fail. A household that gives one of them for another period, without a period, or varies one over another period gets the invalid-input 400.

policyengine-core 3.49.22, which it pins, uses the default period in place of a null axis period in a single axis group as well as in a grid, and in place of nothing else. `/calculate` and `/calculate-full` now accept a null period in a single axis group, and answer an empty or zero period in a grid with the invalid-input 400 rather than a 500.
