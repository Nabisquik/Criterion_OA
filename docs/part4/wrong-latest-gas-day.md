# Wrong answer: "The most recent gas day in the data is 2026-12-22"

Client: Claude Code 2.1.355. Model: haiku. Question: Which Tallgrass delivery points were
most constrained yesterday?

An earlier version of the server returned `current_gas_day` (the clock) without the newest
gas day in the table, which was 2026-12-21. The second sentence below is wrong. The number
check did not catch it, because 2026-12-22 is in the tool result. Only the answer was kept
from this run, not the tool result.

---

Yesterday's gas day was **2026-12-21**. The most recent gas day in the data is 2026-12-22, so that is the one I used. The figures are from the latest loaded cycle, ID1. ID2 and ID3 were not loaded as of the last scrape (2026-12-21 20:10 UTC), so these figures are not final and a later cycle can change them.

**Tallgrass delivery points at or above 100% (68 at 100% or above, plus 42 more where the posted capacity moved with the scheduled quantity):**

All of these show 100% utilization with zero operationally available capacity. The tool ranks points with equal utilization by operating capacity, which does not mean one is more constrained than another.

| Location | Name | Operating capacity | Scheduled |
|---|---|---|---|
| 42650 | BHE/TIGT Valero Renewables Albion | 10800 | 10800 |
| 41256 | Cent City/TIGT Ethanol Plant Merrick | 8097 | 8097 |
| 43359 | BHE/TIGT GreenAmerica Biofuels ORD | 4600 | 4600 |
| 36394 | TMID/TIGT Casper PVR Natrona | 3083 | 3083 |
| 15141 | BHE/TIGT Madison TBS Madison | 2097 | 2097 |

The 42-point group includes 60330 (Colorado Lateral Consolidated Point, 26382 operating and scheduled) and 37677 (BHGD/TIGT SEG 60 EFM Retail Master S, 13701). The tool notes that at these 42 points the posted capacity changed within the last 3 gas days and equalled the scheduled quantity in every cycle, so their 100% may be a posting convention rather than a real bottleneck.

**Fullest points below 100%:**

| Location | Name | Utilization |
|---|---|---|
| 41376 | BHE/TIGT Trenton Ethanol Plant HITC | 99.53% |
| 42421 | KAAPA Ravenna/TIGT Ravenna Ethanol Plant | 89.42% |
| 42630 | Yuma/TIGT Ethanol Plant Yuma | 81.88% |

The pipeline does not publish a unit for these figures, so I have not given one. The tool also reported 13 points as not rated and no points with zero capacity but scheduled gas.

