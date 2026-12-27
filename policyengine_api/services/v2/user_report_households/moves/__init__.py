"""Household links that move with the association a PATCH changes.

A user-report association's PATCH naming another report, or a
user-household association's PATCH naming another household, moves the
association's links: each ``user_report_user_households`` row comes to name
a new household report and its run, for the report's first year when the new
report doesn't calculate the row's own, or is deleted when another row of the
same user-household association takes that year.
"""
