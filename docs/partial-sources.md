# Independent source availability

An offer and its leaderboards have distinct lifetimes. The deal and comparison
tools return one race record per active code with its dates, calculation,
source freshness, failure reason and separate eligibility evidence. A missing
benefit record or inactive race is distinct from an upstream outage. Retain the
legacy example for a single board. Never compare incomplete or stale groups.
For comparable dollar pools keep the existing largest-pool rule. A prize pool
cannot establish an individual user's eligibility or expected value.

Complete coverage requires unique, contiguous ranks starting at one,
finite nonnegative volume or fees, and an amount in each reward column.
For the two-part points and USDC board, preserve the components by unit
in `prize_pools` and `prize_components`. Do not produce a combined cash
amount. An unsupported reward structure prevents selection. The last
paid rank can receive a reward in either component.

A published eligibility flag applies to that entry only. Missing flags
remain unknown. The race's example flags and the referring venue's
conditions occupy separate fields. Duplicate codes represent a single
ambiguous source, regardless of how many times they occur.

Interface details and country lists share identity, version, lifecycle, network,
evidence time and fetch metadata. A catalog generation date and a cache fill
time are distinct from a probe's timestamp. No probe means no observation time.
Direct lookup is historical for closed records. The default list excludes
closed records and an explicit history option includes them. The optional
CSV uses exactly the selected rows of the same JSON response.
