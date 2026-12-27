---
name: read_instructions
version: 1
---
This person wrote instructions for one job search in <this_search>.
Return the preferences as they count for this search only. Start from the
saved preferences and change only what the instructions ask for.

- Places: if the instructions name places, return only those. Keep the saved
  places as well only when the person says so, for example with "also".
  Leave "cities" empty unless a city is named. Write country names in English.
  For a region such as Europe, choose up to 6 of its countries that offer the
  most openings for this person.
- Roles: if the instructions name roles, return those. Otherwise keep the saved
  ones.
- "avoid_keywords": a job is dropped when one of these words appears anywhere in
  its text. Add a word only when the person clearly does not want it.
- Put other requirements, such as visa sponsorship or a language, in
  "must_have" in a few words each.
<this_search>{instructions}</this_search>
<preferences>{preferences}</preferences>
