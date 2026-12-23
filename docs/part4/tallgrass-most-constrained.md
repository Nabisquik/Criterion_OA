# Which Tallgrass delivery points were most constrained yesterday?

Client: Claude Code 2.1.355. Model: claude-opus-5-6.

**User:** Which Tallgrass delivery points were most constrained yesterday?

**Tool call:** `most_constrained({"pipeline": "Tallgrass", "gas_day": "2026-12-21", "direction": "delivery"})`

<details><summary>Tool result</summary>

```json
{
 "pipeline": "TALLGRASS INTERSTATE GAS TRANSMISSION, LLC",
 "latest_gas_day_loaded": "2026-12-22",
 "direction": "delivery",
 "gas_day": "2026-12-21",
 "unit": "MMBtu",
 "ranked_by": "utilization_pct = 100 * scheduled_quantity / operating_capacity, latest cycle of the gas day",
 "points_total": 248,
 "points_rated": 235,
 "points_not_rated": 13,
 "at_or_above_100_pct": {
  "count": 72,
  "shown": 10,
  "points": [
   {
    "location": "42650",
    "name": "BHE/TIGT VALERO RENEWABLES ALBION",
    "cycle": "ID3",
    "operating_capacity": 10800,
    "scheduled_quantity": 10800,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "60800",
    "name": "BHGD/TIGT WESTERN SUGAR - BOILER",
    "cycle": "ID3",
    "operating_capacity": 10300,
    "scheduled_quantity": 10300,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "41256",
    "name": "CENT CITY/TIGT ETHANOL PLANT MERRICK",
    "cycle": "ID3",
    "operating_capacity": 8097,
    "scheduled_quantity": 8097,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "43359",
    "name": "BHE/TIGT GREENAMERICA BIOFUELS ORD",
    "cycle": "ID3",
    "operating_capacity": 4600,
    "scheduled_quantity": 4600,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "39936",
    "name": "BHGD/TIGT SEG 105 EFM RETAIL MASTER",
    "cycle": "ID3",
    "operating_capacity": 3188,
    "scheduled_quantity": 3188,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "36394",
    "name": "TMID/TIGT CASPER PVR NATRONA",
    "cycle": "ID3",
    "operating_capacity": 3083,
    "scheduled_quantity": 3083,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "44371",
    "name": "BRIDGEPO/TIGT ETHANOL MORRILL",
    "cycle": "ID3",
    "operating_capacity": 2998,
    "scheduled_quantity": 2998,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "15141",
    "name": "BHE/TIGT MADISON TBS MADISON",
    "cycle": "ID3",
    "operating_capacity": 2097,
    "scheduled_quantity": 2097,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "38080",
    "name": "BHGD/TIGT SEG 470 EFM RETAIL MASTER",
    "cycle": "ID3",
    "operating_capacity": 1839,
    "scheduled_quantity": 1839,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "39037",
    "name": "MWE/TIGT SEG 290 EFM RETAIL MASTER",
    "cycle": "ID3",
    "operating_capacity": 1801,
    "scheduled_quantity": 1801,
    "operationally_available": 0,
    "utilization_pct": 100
   }
  ]
 },
 "at_100_pct_capacity_follows_scheduled": {
  "count": 38,
  "shown": 10,
  "points": [
   {
    "location": "60330",
    "name": "Colorado Lateral Consolidated Point",
    "cycle": "ID3",
    "operating_capacity": 26526,
    "scheduled_quantity": 26526,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "37677",
    "name": "BHGD/TIGT SEG 60 EFM RETAIL MASTER S",
    "cycle": "ID3",
    "operating_capacity": 13374,
    "scheduled_quantity": 13374,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "38012",
    "name": "BHGD/TIGT SEG 430 EFM RETAIL MASTER",
    "cycle": "ID3",
    "operating_capacity": 7404,
    "scheduled_quantity": 7404,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "700794",
    "name": "CHIEF ET/TIGT ETHANOL PLANT ADAMS",
    "cycle": "ID3",
    "operating_capacity": 6989,
    "scheduled_quantity": 6989,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "38177",
    "name": "BHGD/TIGT SEG 58 EFM RETAIL MASTER U",
    "cycle": "ID3",
    "operating_capacity": 4706,
    "scheduled_quantity": 4706,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "37857",
    "name": "BHGD/TIGT SEG 215 EFM RETAIL MASTER",
    "cycle": "ID3",
    "operating_capacity": 3186,
    "scheduled_quantity": 3186,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "37824",
    "name": "BHGD/TIGT SEG 190 EFM RETAIL MASTER",
    "cycle": "ID3",
    "operating_capacity": 2899,
    "scheduled_quantity": 2899,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "38151",
    "name": "BHGD/TIGT SEG 50 EFM RETAIL MASTER U",
    "cycle": "ID3",
    "operating_capacity": 2849,
    "scheduled_quantity": 2849,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "38062",
    "name": "BHGD/TIGT SEG 460 EFM RETAIL MASTER",
    "cycle": "ID3",
    "operating_capacity": 2627,
    "scheduled_quantity": 2627,
    "operationally_available": 0,
    "utilization_pct": 100
   },
   {
    "location": "37800",
    "name": "BHGD/TIGT SEG 410 EFM RETAIL MASTER",
    "cycle": "ID3",
    "operating_capacity": 2615,
    "scheduled_quantity": 2615,
    "operationally_available": 0,
    "utilization_pct": 100
   }
  ]
 },
 "below_100_pct": {
  "count": 125,
  "shown": 10,
  "points": [
   {
    "location": "41376",
    "name": "BHE/TIGT TRENTON ETHANOL PLANT HITC",
    "cycle": "ID3",
    "operating_capacity": 3000,
    "scheduled_quantity": 2986,
    "operationally_available": 14,
    "utilization_pct": 99.53
   },
   {
    "location": "42421",
    "name": "KAAPA RAVENNA/TIGT RAVENNA ETHANOL PLANT",
    "cycle": "ID3",
    "operating_capacity": 8000,
    "scheduled_quantity": 7154,
    "operationally_available": 846,
    "utilization_pct": 89.42
   },
   {
    "location": "42630",
    "name": "YUMA/TIGT ETHANOL PLANT YUMA",
    "cycle": "ID3",
    "operating_capacity": 4000,
    "scheduled_quantity": 3275,
    "operationally_available": 725,
    "utilization_pct": 81.88
   },
   {
    "location": "700792",
    "name": "BHE/TIGT DINKLAGE CO LLC FEED UPSTR",
    "cycle": "ID3",
    "operating_capacity": 200,
    "scheduled_quantity": 161,
    "operationally_available": 39,
    "utilization_pct": 80.5
   },
   {
    "location": "15149",
    "name": "BHE/TIGT NORFOLK  TBS  #2 MADI",
    "cycle": "ID3",
    "operating_capacity": 14452,
    "scheduled_quantity": 11415,
    "operationally_available": 3037,
    "utilization_pct": 78.99
   },
   {
    "location": "15200",
    "name": "BHE/TIGT HST-HEB HAMILTON",
    "cycle": "ID3",
    "operating_capacity": 1579,
    "scheduled_quantity": 1175,
    "operationally_available": 404,
    "utilization_pct": 74.41
   },
   {
    "location": "45213",
    "name": "BHE/TIGT GOTTSCH FEED RED CLOUD WEB",
    "cycle": "ID3",
    "operating_capacity": 200,
    "scheduled_quantity": 147,
    "operationally_available": 53,
    "utilization_pct": 73.5
   },
   {
    "location": "46717",
    "name": "BHE/TIGT SCHRAMM FEED LOT YUMA",
    "cycle": "ID3",
    "operating_capacity": 100,
    "scheduled_quantity": 70,
    "operationally_available": 30,
    "utilization_pct": 70
   },
   {
    "location": "41097",
    "name": "NWC/TIGT KAAPA ETHANOL MINDEN PLANT",
    "cycle": "ID3",
    "operating_capacity": 5800,
    "scheduled_quantity": 4058,
    "operationally_available": 1742,
    "utilization_pct": 69.97
   },
   {
    "location": "700654",
    "name": "BHE/TIGT YUMA DISTRICT HOSPITAL YUM",
    "cycle": "ID3",
    "operating_capacity": 80,
    "scheduled_quantity": 55,
    "operationally_available": 25,
    "utilization_pct": 68.75
   }
  ]
 },
 "zero_capacity_with_scheduled_gas": {
  "count": 0,
  "shown": 0,
  "points": []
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
  "last_scraped_utc": "2026-12-23 04:34"
 },
 "notes": [
  "110 points are at or above 100 %. Points with equal utilization are tied: they are listed by operating capacity, largest first, and that order does not mean one is more constrained than another.",
  "At 38 of them (group at_100_pct_capacity_follows_scheduled) the posted capacity changed within the last 3 gas days and equalled the scheduled quantity in every cycle. Their 100 % may be how the pipeline posts them, not a bottleneck. For the other points at 100 % the data does not show this pattern, which does not prove that they are real bottlenecks."
 ],
 "gas_day_now": "2026-12-22"
}
```

</details>

**Claude:**

There is no single most constrained point: **110 Tallgrass Interstate (TIGT) delivery points were tied at or above 100% utilization** on gas day 2026-12-21. These figures are from ID3, the latest cycle, in MMBtu.

**At or above 100%, first group: 10 of 72 shown**

All of these are at exactly 100%, with 0 operationally available.

| Location | Name | Operating capacity | Scheduled |
|---|---|---|---|
| 42650 | Valero Renewables Albion | 10,800 | 10,800 |
| 60800 | Western Sugar - Boiler | 10,300 | 10,300 |
| 41256 | Ethanol Plant Merrick | 8,097 | 8,097 |
| 43359 | GreenAmerica Biofuels Ord | 4,600 | 4,600 |
| 39936 | Seg 105 EFM Retail Master | 3,188 | 3,188 |
| 36394 | Casper PVR Natrona | 3,083 | 3,083 |
| 44371 | Ethanol Morrill | 2,998 | 2,998 |
| 15141 | Madison TBS | 2,097 | 2,097 |
| 38080 | Seg 470 EFM Retail Master | 1,839 | 1,839 |
| 39037 | Seg 290 EFM Retail Master | 1,801 | 1,801 |

The order is by operating capacity, largest first. It doesn't mean one point is more constrained than another.

**At 100%, but capacity follows scheduled gas: 38 points**
- At these points, posted capacity changed within the last 3 gas days and equalled the scheduled quantity in every cycle. Their 100% may be how the pipeline posts them, not a bottleneck.
- The first listed are Colorado Lateral Consolidated Point (60330) at 26,526, Seg 60 EFM Retail Master (37677) at 13,374 and Seg 430 EFM Retail Master (38012) at 7,404.

**Fullest below 100%: 3 of 125 shown**

| Location | Name | Operating capacity | Scheduled | Available | Utilization |
|---|---|---|---|---|---|
| 41376 | Trenton Ethanol Plant | 3,000 | 2,986 | 14 | 99.53% |
| 42421 | Ravenna Ethanol Plant | 8,000 | 7,154 | 846 | 89.42% |
| 42630 | Ethanol Plant Yuma | 4,000 | 3,275 | 725 | 81.88% |

**Limits of the data**
- Being full only means scheduled gas equals posted capacity. The first group doesn't show the capacity-follows-scheduled pattern, but that doesn't prove those points are real bottlenecks.
- Of 248 delivery points, 235 could be rated and 13 could not.

I can list up to 50 points per group if you want more of the full ones.

**Number check:** every number in the answer appears in the question or a tool result.
