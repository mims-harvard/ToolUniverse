Answers recorded from https://dw.euro.who.int/api/v5 on 2026-12-20 (UTC), API
version 5.0.0.76, and trimmed. No key is needed.

Source: WHO Regional Office for Europe, WHO/Europe Data Warehouse. WHO's terms
apply to these excerpts and are not those of this repository:
https://www.who.int/about/policies/publishing/copyright and
https://www.who.int/about/policies/publishing/data-policy/terms-and-conditions

The values are as the API sent them. Every file keeps only the keys that
`src/tooluniverse/who_europe_tool.py` reads, so links, contact fields, sort
orders, `who_code`, `fact_id`, `data_mask`, `metadata_updated_on`,
`notes_updated_on` and, outside `data_sets.json`, `updated_on` are left out.
What else was cut:

- `data_sets.json`: 4 of the 22 data sets. `measures.json`: 21 of the 2,668
  measures. `data_set_HFAMDB.json`: the measures of that list that belong to the
  mortality database.
- `countries.json`, `country_groups.json`, `country_group_CARINFONET.json` and
  `version.json`: every record.
- `meta_<measure>.json`:
  `/measures/<measure>?output=metadata,notes,data_sets,dimensions,classifications`
  with 9 countries and groups at most per dimension, the notes of 3 countries at
  most, and only the `UNIT_TYPE` entry of `metadata`.
- `data_<measure>_<filter>.json`: `/measures/<measure>?output=data,data_sets,metadata`
  with the filter that the name gives. `metadata` is cut as above, and
  `data_HFAMDB_113_2019_ALL.json` keeps 3 of the country rows and 2 of the rows
  with averages of country groups. The others have every row.
- `dimensions_H2020_21.json`: one of the few measures with no COUNTRY dimension,
  with the codes of its dimensions only.
- `error_400_country.json`: what a COUNTRY filter on that measure answers (HTTP
  400). An unknown measure code with the same filter gets the same body.
- `error_404_measure.json`: an unknown measure code without a filter (HTTP 404).
- `data_CAHB_SURVEY_30_ALB_KAZ.json` and `dimensions_CAHB_SURVEY_30.json`,
  recorded on 2026-12-21: a survey measure whose rows for Albania and
  Kazakhstan hold the answers "Did not participate in survey" and "Yes". The
  dimensions list keeps 2 countries and 1 group.
