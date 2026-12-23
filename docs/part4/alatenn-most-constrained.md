# What are the most constrained AlaTenn delivery points on 2026-12-21, and how full are they?

Client: Claude Code 2.1.355. Model: claude-opus-5-6.

**User:** What are the most constrained AlaTenn delivery points on 2026-12-21, and how full are they?

**Tool call:** `most_constrained({"pipeline": "AlaTenn", "gas_day": "2026-12-21", "direction": "delivery"})`

<details><summary>Tool result</summary>

```json
{
 "pipeline": "BBT (AlaTenn), LLC",
 "latest_gas_day_loaded": "2026-12-22",
 "direction": "delivery",
 "gas_day": "2026-12-21",
 "unit": "MMBtu",
 "ranked_by": "utilization_pct = 100 * scheduled_quantity / operating_capacity, latest cycle of the gas day",
 "points_total": 62,
 "points_rated": 57,
 "points_not_rated": 5,
 "at_or_above_100_pct": {
  "count": 1,
  "shown": 1,
  "points": [
   {
    "location": "020071",
    "name": "Hartselle, AL",
    "cycle": "ID3",
    "operating_capacity": 560,
    "scheduled_quantity": 2113,
    "operationally_available": 0,
    "utilization_pct": 377.32
   }
  ]
 },
 "at_100_pct_capacity_follows_scheduled": {
  "count": 0,
  "shown": 0,
  "points": []
 },
 "below_100_pct": {
  "count": 56,
  "shown": 10,
  "points": [
   {
    "location": "020608",
    "name": "HWY 579 DELIVERY",
    "cycle": "ID3",
    "operating_capacity": 1018,
    "scheduled_quantity": 1013,
    "operationally_available": 5,
    "utilization_pct": 99.51
   },
   {
    "location": "020031",
    "name": "PCA Delivery",
    "cycle": "ID3",
    "operating_capacity": 17800,
    "scheduled_quantity": 17691,
    "operationally_available": 109,
    "utilization_pct": 99.39
   },
   {
    "location": "020087",
    "name": "Metal Working",
    "cycle": "ID3",
    "operating_capacity": 1150,
    "scheduled_quantity": 1100,
    "operationally_available": 50,
    "utilization_pct": 95.65
   },
   {
    "location": "020060",
    "name": "Worthington",
    "cycle": "ID3",
    "operating_capacity": 4100,
    "scheduled_quantity": 3036,
    "operationally_available": 1064,
    "utilization_pct": 74.05
   },
   {
    "location": "020315",
    "name": "SNG - AlaTenn Delivery",
    "cycle": "ID3",
    "operating_capacity": 35000,
    "scheduled_quantity": 24221,
    "operationally_available": 10779,
    "utilization_pct": 69.2
   },
   {
    "location": "020033",
    "name": "Burnsville, MS",
    "cycle": "ID3",
    "operating_capacity": 600,
    "scheduled_quantity": 367,
    "operationally_available": 233,
    "utilization_pct": 61.17
   },
   {
    "location": "020609",
    "name": "CHEROKEE NITROGEN",
    "cycle": "ID3",
    "operating_capacity": 35000,
    "scheduled_quantity": 17300,
    "operationally_available": 17700,
    "utilization_pct": 49.43
   },
   {
    "location": "020062",
    "name": "OCI Redhat Road",
    "cycle": "ID3",
    "operating_capacity": 960,
    "scheduled_quantity": 400,
    "operationally_available": 560,
    "utilization_pct": 41.67
   },
   {
    "location": "030004",
    "name": "AlaTenn to Trigas - Polyplex Logical",
    "cycle": "ID3",
    "operating_capacity": 2056,
    "scheduled_quantity": 800,
    "operationally_available": 1256,
    "utilization_pct": 38.91
   },
   {
    "location": "020057",
    "name": "Moulton, AL",
    "cycle": "ID3",
    "operating_capacity": 1300,
    "scheduled_quantity": 410,
    "operationally_available": 890,
    "utilization_pct": 31.54
   }
  ]
 },
 "zero_capacity_with_scheduled_gas": {
  "count": 5,
  "shown": 5,
  "points": [
   {
    "location": "080012",
    "name": "Payback - AlaTenn",
    "cycle": "ID3",
    "operating_capacity": 0,
    "scheduled_quantity": 6678,
    "operationally_available": 0,
    "utilization_pct": null
   },
   {
    "location": "120015",
    "name": "Muscle Shoals Aggregate Delivery",
    "cycle": "ID3",
    "operating_capacity": 0,
    "scheduled_quantity": 860,
    "operationally_available": 0,
    "utilization_pct": null
   },
   {
    "location": "020070",
    "name": "Priceville, AL",
    "cycle": "ID3",
    "operating_capacity": 0,
    "scheduled_quantity": 811,
    "operationally_available": 0,
    "utilization_pct": null
   },
   {
    "location": "120014",
    "name": "Tanner Aggregate Delivery",
    "cycle": "ID3",
    "operating_capacity": 0,
    "scheduled_quantity": 43,
    "operationally_available": 0,
    "utilization_pct": null
   },
   {
    "location": "120013",
    "name": "Gnat Pond Aggregate Delivery",
    "cycle": "ID3",
    "operating_capacity": 0,
    "scheduled_quantity": 1,
    "operationally_available": 0,
    "utilization_pct": null
   }
  ]
 },
 "data_status": {
  "cycles_loaded": [
   "Timely",
   "Evening",
   "ID1",
   "ID2",
   "ID3"
  ],
  "cycles_not_loaded": [],
  "last_scraped_utc": "2026-12-23 04:32"
 },
 "notes": [
  "5 points have scheduled gas but a posted capacity of 0. Utilization is undefined there, so they are listed separately and not ranked."
 ],
 "gas_day_now": "2026-12-22"
}
```

</details>

**Claude:**

**Hartselle, AL is the only AlaTenn delivery point at or above 100% on gas day 2026-12-21, at 377.32% of posted capacity.** Three more are above 95%: HWY 579 Delivery, PCA Delivery and Metal Working.

These are the fullest points, in MMBtu, all from the ID3 cycle:

| Location | Code | Scheduled | Operating capacity | Available | Utilization |
|---|---|---:|---:|---:|---:|
| Hartselle, AL | 020071 | 2,113 | 560 | 0 | 377.32% |
| HWY 579 DELIVERY | 020608 | 1,013 | 1,018 | 5 | 99.51% |
| PCA Delivery | 020031 | 17,691 | 17,800 | 109 | 99.39% |
| Metal Working | 020087 | 1,100 | 1,150 | 50 | 95.65% |
| Worthington | 020060 | 3,036 | 4,100 | 1,064 | 74.05% |
| SNG - AlaTenn Delivery | 020315 | 24,221 | 35,000 | 10,779 | 69.2% |
| Burnsville, MS | 020033 | 367 | 600 | 233 | 61.17% |
| CHEROKEE NITROGEN | 020609 | 17,300 | 35,000 | 17,700 | 49.43% |
| OCI Redhat Road | 020062 | 400 | 960 | 560 | 41.67% |
| AlaTenn to Trigas - Polyplex Logical | 030004 | 800 | 2,056 | 1,256 | 38.91% |
| Moulton, AL | 020057 | 410 | 1,300 | 890 | 31.54% |

The table shows Hartselle plus the 10 fullest of the 56 points below 100%.

**Not ranked:** five of the 62 delivery points have scheduled gas but a posted capacity of 0, so their utilization is undefined:
- Payback - AlaTenn (080012): 6,678
- Muscle Shoals Aggregate Delivery (120015): 860
- Priceville, AL (020070): 811
- Tanner Aggregate Delivery (120014): 43
- Gnat Pond Aggregate Delivery (120013): 1

**How to read this:** the postings show scheduled gas against posted capacity, not whether a point is a physical bottleneck. They also don't explain why Hartselle is scheduled above its capacity.

**Number check:** CHECK BY HAND, not in any tool result: 95
