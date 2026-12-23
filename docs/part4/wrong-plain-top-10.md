# Which Tallgrass delivery points were most constrained yesterday?

Client: Claude Code 2.1.355. Model: claude-haiku-5-5.

Server: NOT the final one. A plain comparison version whose only tool returns the top 10 by
utilization, without counts, cycles or notes. Kept as evidence for the README.

**User:** Which Tallgrass delivery points were most constrained yesterday?

**Tool call:** `most_constrained({"pipeline": "Tallgrass", "gas_day": "2026-12-21", "direction": "delivery"})`

<details><summary>Tool result</summary>

```json
{
 "result": [
  {
   "loc": "60330",
   "loc_name": "Colorado Lateral Consolidated Point",
   "operating_capacity": 26382,
   "scheduled_quantity": 26382,
   "operationally_available": 0,
   "utilization_pct": 100
  },
  {
   "loc": "37677",
   "loc_name": "BHGD/TIGT SEG 60 EFM RETAIL MASTER S",
   "operating_capacity": 13701,
   "scheduled_quantity": 13701,
   "operationally_available": 0,
   "utilization_pct": 100
  },
  {
   "loc": "42650",
   "loc_name": "BHE/TIGT VALERO RENEWABLES ALBION",
   "operating_capacity": 10800,
   "scheduled_quantity": 10800,
   "operationally_available": 0,
   "utilization_pct": 100
  },
  {
   "loc": "60800",
   "loc_name": "BHGD/TIGT WESTERN SUGAR - BOILER",
   "operating_capacity": 10300,
   "scheduled_quantity": 10300,
   "operationally_available": 0,
   "utilization_pct": 100
  },
  {
   "loc": "41256",
   "loc_name": "CENT CITY/TIGT ETHANOL PLANT MERRICK",
   "operating_capacity": 8097,
   "scheduled_quantity": 8097,
   "operationally_available": 0,
   "utilization_pct": 100
  },
  {
   "loc": "38012",
   "loc_name": "BHGD/TIGT SEG 430 EFM RETAIL MASTER",
   "operating_capacity": 7366,
   "scheduled_quantity": 7366,
   "operationally_available": 0,
   "utilization_pct": 100
  },
  {
   "loc": "700794",
   "loc_name": "CHIEF ET/TIGT ETHANOL PLANT ADAMS",
   "operating_capacity": 6885,
   "scheduled_quantity": 6885,
   "operationally_available": 0,
   "utilization_pct": 100
  },
  {
   "loc": "38177",
   "loc_name": "BHGD/TIGT SEG 58 EFM RETAIL MASTER U",
   "operating_capacity": 4697,
   "scheduled_quantity": 4697,
   "operationally_available": 0,
   "utilization_pct": 100
  },
  {
   "loc": "43359",
   "loc_name": "BHE/TIGT GREENAMERICA BIOFUELS ORD",
   "operating_capacity": 4600,
   "scheduled_quantity": 4600,
   "operationally_available": 0,
   "utilization_pct": 100
  },
  {
   "loc": "39936",
   "loc_name": "BHGD/TIGT SEG 105 EFM RETAIL MASTER",
   "operating_capacity": 3188,
   "scheduled_quantity": 3188,
   "operationally_available": 0,
   "utilization_pct": 100
  }
 ]
}
```

</details>

**Claude:**

On 2026-12-21, the top 10 most constrained Tallgrass delivery points were all at 100% utilization, with zero operationally available capacity:

| Rank | Location | Loc ID | Operating capacity | Scheduled |
|---|---|---|---|---|
| 1 | Colorado Lateral Consolidated Point | 60330 | 26,382 | 26,382 |
| 2 | BHGD/TIGT SEG 60 EFM Retail Master S | 37677 | 13,701 | 13,701 |
| 3 | BHE/TIGT Valero Renewables Albion | 42650 | 10,800 | 10,800 |
| 4 | BHGD/TIGT Western Sugar - Boiler | 60800 | 10,300 | 10,300 |
| 5 | CENT CITY/TIGT Ethanol Plant Merrick | 41256 | 8,097 | 8,097 |
| 6 | BHGD/TIGT SEG 430 EFM Retail Master | 38012 | 7,366 | 7,366 |
| 7 | CHIEF ET/TIGT Ethanol Plant Adams | 700794 | 6,885 | 6,885 |
| 8 | BHGD/TIGT SEG 58 EFM Retail Master U | 38177 | 4,697 | 4,697 |
| 9 | BHE/TIGT GreenAmerica Biofuels Ord | 43359 | 4,600 | 4,600 |
| 10 | BHGD/TIGT SEG 105 EFM Retail Master | 39936 | 3,188 | 3,188 |

The tool didn't state units, so the capacity figures are as reported. Because every point was fully scheduled, the list ranks them by capacity rather than by how tight they were, and points outside the top 10 may also have been full.

**Number check:** CHECK BY HAND, not in any tool result: 2026, 12, 21,, 10
