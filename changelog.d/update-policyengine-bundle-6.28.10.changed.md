Update the PolicyEngine bundle to 6.28.10.

`/calculate-full`, which adds every variable a household lacks, now leaves out policyengine-uk's nine Universal Credit reclaim variables (`uc_reclaim_earnings` and the others). From policyengine-uk 3.12.0 the model accepts them only for one calendar month, and refuses them for a year even when they're only requested, so every full UK calculation would otherwise fail. policyengine-uk 3.0.1, the version before this change, has none of them, so a full UK calculation returns the same variables as before.
