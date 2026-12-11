---
doc_id: POL-ESC-001
title: Escalation criteria for money mule alerts
doc_type: policy
pack: neutral
version: 1.0.0
references:
  - Wolfsberg Group principles for using AI and ML in financial crime compliance (Dec 2022)
---

## S1 Purpose

This policy sets the criteria that support a recommendation to escalate or close a money mule alert. The recommendation is advisory. An authorised analyst makes the decision and records the rationale.

## C1 Rapid pass-through indicator is triggered

The validated rapid pass-through rule triggers, which means that at least 80 percent of inflow value left the account within 24 hours and the inflow value is material.

## C2 Risk model score meets the decision threshold

The validated money mule risk model returns a score at or above the decision threshold and provides reason codes that explain the score.

## C3 Devices are shared with nearby-opened accounts

The account shares devices with at least two other accounts, and at least one of them was opened within 30 days of this account.

## C4 Account belongs to a linked community with an opening burst

The account belongs to a linked community of at least four accounts, and a majority of those accounts were opened within a 21-day window.

## D1 Decision rule for the recommendation

Recommend escalation when at least three of the four criteria are met. Recommend closure when at most one criterion is met. Otherwise report that the evidence is insufficient and ask the analyst to review the case in full.

## D2 Recommendation is advisory

The recommendation never replaces analyst judgement. The analyst may approve, escalate or close regardless of the recommendation and must record the reasoning.
