# Copyright (c) 2026, 2027 John Carter. All rights reserved.
"""The plain-code answer check for a partner-ask answer (#656).

The model answers a partner-ask question only by calling ``submit_answer``
with a list of statements. Each statement lists the facts it rests on, and
each fact names the read, and the row and column, it came from. This
module accepts or refuses the whole answer before anything streams
(contract v1 §7: nothing unchecked is ever streamed). There is no model
in it. The rules are the design comment on #656, applied to the tool
answers of contract §4 and the table facts of §5
(``docs/contracts/partner-ask-v2.md``).

- **Pure.** No I/O, no logging, no clock reads (every date comes from a
  read's own clock, §4.3) and no randomness. Equal inputs give equal
  results, and no input is changed.
- **Never raises.** The submission is the model's and the read results are
  the partner's, so neither is trusted. An odd shape in the submission is
  a ``shape`` reason. Odd partner data simply can't be matched. A fault
  anywhere else fails closed, as one ``shape`` reason.
- **Reasons are in Channel's wording.** A reason is a code plus 1-based
  statement and fact positions. Its message is a fixed sentence built
  from those alone. It never holds a column name, a value, a title, a
  project, or any text from the submission or the reads, so it is safe to
  hand back to the model for its one retry. The one addition: a ``shape``
  reason for characters off the allowlist names up to four of them by
  code point, written U+XXXX, never as the characters themselves.
- **The rules lean toward refusing.** A false refusal costs the model its
  retry. A false accept shows the person a claim nobody checked.

How the text is read:

- **Characters are allowlisted.** A statement may hold printable ASCII, the
  typographic marks ‘ ’ “ ” – — …, the no-break space and the degree sign
  °, letters, combining marks inside a word, and decimal digits. Anything
  else is ``shape``: emoji, other symbols, full-width punctuation, control,
  format, surrogate, private-use and unassigned code points, and the
  default-ignorable fillers and variation selectors.
- **A degree sign may carry its unit.** A capital C or F right after it,
  or one space on ("58.9°F", "58.9° C"), is a unit and not a name. The
  number before it is still a number that must be listed.
- **The rules run on an NFKC copy** with every dash as "-", so full-width
  and maths-alphabet letters read as the words they look like.
- **A word with a non-ASCII letter is a name.** It must be in a listed text
  value, a cited read's title or a cited read's column names (below), so a
  look-alike ("nо" with a Cyrillic о) never passes as the word it imitates.
- **A few abbreviations are never names**: ETA, ID, OK, UTC and GMT, in
  exactly that case ("Eta" is still a name). AM and PM are not among them:
  after a time the time rule reads them, so "9:30 PM" must be a listed
  time, and alone they are names unless a listed value holds them. UTC
  and GMT, in any case and with or without a possessive ("UTC's"), name a
  time zone, so each needs a listed time at offset zero (Z, +00:00 or
  -00:00) or a listed value holding the word, and is otherwise
  ``unlisted_date``: home time is not UTC.
- **A cited read's column names are listed names, where its answer bears
  them out.** For the name rule only, the words of each column name of a
  ``rows`` read the statement cites are listed: the keys of the rows it
  gave, the ``columns`` its answer names, its ``as_of_column``, and a cited
  cell's own column when the cell holds the value cited. The model chose
  the read's arguments, so a column they name (``columns``, a ``where``
  field, ``sort`` without its "-", ``count_by``) counts only when a
  returned row holds it or the answer names it. One exception: when the
  read gave no rows, a column it filtered, sorted or counted by also counts
  when it searched rows (``searched`` over 0) and calls that column neither
  empty nor blank. §4.2 has ``empty_columns`` name every filtered, sorted
  or counted column that no row holds anything in, judged over the table
  (the none rule reads it so too, or no filtered total of 0 could ever say
  none), and a column the partner does not have holds nothing in any row.
  So "No day is logged in kWh" passes from a read filtered on ``kwh`` that
  gave no rows. A name is split on "_", "-", "." and camel case and
  case-folded, and two neighbouring camel-case pieces also count as one,
  so ``kwh``, ``power_kwh`` and ``PowerKWh`` all list "kWh". A column name
  admits only its own words, and only as names: never a number, an amount
  ("half", "thousands"), a date, a month or a weekday, and nothing is
  taken from ``about`` or a description. A column of a read the statement
  does not cite lists nothing.
- **Code writes every order it is sent (#711).** The highest, lowest,
  latest or earliest may be an order statement: ``{"order": {"read":
  "rN", "name": "<column>"}, "project": ...}``, text and facts only null or
  empty. Channel writes it from the ``rows`` read's first row, in its first
  sort column: highest or lowest for a finite number (never written with an
  exponent), latest or earliest for a real §4.2 date or time whose weekday
  fits (``ORDER_WORDS``), and no other kind of value. The optional ``name``
  column's cell names the row: a date as it is, other text quoted as a
  filter value is, never a number, and nothing when it is the sort column.
  With none, "The highest kwh is 31.7." The read's filters lead ('Of the
  reviews that have status "open", ...'), in the count sentence's words,
  and a tie with the given second row adds ", as does at least one other
  <row>". A search, a ``count_by``, no row, or a value, name, filter,
  column or row word it can't say is ``order_unwritable``. ``not_ordered``,
  ``not_compared``, the sort column in ``empty_columns``, or any later row
  it was given whose value is of another kind or further along the order
  (times with offsets by their instant, other dates by day) is
  ``order_unsure``; a row given twice is one row, and one with nothing
  there no rival. Its facts are the first row's cells, and its read is
  exact for it (§7 (b)) only with no ``where``, and a second row whose
  value differs (a date by its day) or a total of 1. The sentence meets
  the text rules and the project rules as a count's does. Like a count, it
  trusts the partner to have applied its filters: a first row that doesn't
  match one is not caught.
- **Code writes every count (#694).** A count, or a claim that there are
  none, is a count statement: ``{"count": {"read": "rN"}, "project": ...}``,
  with ``"key"`` for one entry of a ``count_by`` read; a left-out project is
  null, and text or facts are allowed only as null or empty.
  Channel checks it rests on a ``rows`` read this question made (the
  ``_cite`` rules a fact meets), then writes the sentence from that read's
  own arguments: its total or the entry's rows, the table's ``row_is``
  word, and every ``where`` filter once (less a filter given twice, and a
  ``contains`` that an ``=`` on its column with the same value implies; a
  filter on an empty cell last), the ``text`` search and the
  counted key, joined with "and" ("2 reviews have status open.", "225 days have
  kwh more than 20.", 'No reviews have status "closed".'). A text search
  is written as what it checks: 'holds every word of "fix login"'. "At
  least" leads when the read has any ``not_compared``; a zero then, over a
  filtered column in ``empty_columns``, or with an ``empty_columns`` it
  can't read, is ``count_unsure``. A ``!=`` matches a row with nothing in
  the column (contract v2 §4.2), so a zero under it is every row and is
  said with "lack" ('No reviews lack status "closed".'). A count
  statement's read, unless it has ``not_compared``, is marked exact for
  it (``Statement.exact_reads``, §7 (a)). A zero from a text search keeps the humble
  form ('I found no review that says "x".'). A count statement with no
  declared project is read as about the project an earlier statement
  declared, as a pronoun would carry it.
  Nothing the model or the partner chose may add a claim to the sentence:
  every text value and the search are quoted, written exactly as compared
  (no spacing tidied away), and one holding a quote mark (or a letter that
  looks like one, or two apostrophes) or a sentence break (a title's full
  stop before a name, "Dr. Sample", or a suffix's at the value's end, "Elm
  St.", is none: VALUE_TITLES and VALUE_SUFFIXES, in their own case), or
  over
  MAX_FILTER_VALUE_CHARS, is refused; a filtered column must be one the
  read's answer bears out and a plain name; the row words must be plain
  nouns (one to three words of letters, none of ROW_WORD_STOPS or a
  number word); arguments in a shape §4.2 doesn't have are refused rather
  than dropped; booleans are never compared. The sentence
  must also pass the rules a model's text must (length and allowlist on
  it, web address and markup on its NFKC copy), or it is
  ``count_unwritable``; the project
  rules then apply to it as to any statement. So a wrong filter shows in
  the answer instead of hiding behind good wording. A text statement that
  cites a ``total`` or a ``count`` fact, or says a count in words
  (COUNT_PHRASES: "several", "a few", "many", ...), or puts a number or a
  word of COUNTING_BEFORE_ROWS ("some", "the one") within two words before
  a table's row word, wherever that number came from, is ``count_in_text``;
  a word of HYPHEN_COMPOUNDS ("one-off"), or a number joined by a real
  hyphen to a word of HYPHEN_UNITS ("a 2-day trip"), is none; a dash is
  no hyphen. A count
  word inside the written text of a cited value is that value's.
  The rules below that rest on a cited total (counts, "at least", none,
  the word-search form, the cutoff form, project totals) still run on a
  text statement, for defense in depth, but it is refused either way.
- **A cutoff the person's own question sets may be said back, in one
  fixed wording only.** (Since #694 a text statement citing a total is
  refused whatever its wording, and a count statement writes this form
  from the filter itself.) The wording is "<total> <row word> have <column>
  <comparison> <limit>", case ignored, with an optional "At least" before
  it and "No" (or "0") for a total of 0: "225 days have kwh more than 20."
  It passes only when all of these hold:
  - the statement cites one fact, the total of a ``rows`` read with
    exactly one ``where`` filter and no word search;
  - that filter compares a number with >, >=, < or <=;
  - the wording names that filter's column (as written, or with "_", "-"
    and "." as spaces), a phrase of CUTOFF_WORDS for its op, and its value;
  - the column's name holds no word of CUTOFF_COLUMN_STOPS and no digit,
    camel-case pieces included, so spelled out it can't turn the wording
    around ("floor_no more than 20" would read as at most 20);
  - the question sets the same op and value (any words of CUTOFF_WORDS
    for that op, right before the number), with no unit (nothing after the
    number but the end of the sentence) or a unit that is a whole part of
    the column's name ("°f" counts as "f"; "Wh" is no part of "kWh"); a
    number followed by anything else, or by "degrees", sets no cutoff;
  - the question holds no word of CUTOFF_TURNS and no contraction ending
    in "n't", with or without its apostrophe ("didnt").

  Anywhere else, a number equal to a cutoff the question sets is
  ``cutoff_form``, whose reason gives the wording, and never listed. Free
  wording was tried twice and let false claims through each time (a
  second cutoff said but never filtered, "in total" read as a sum, a
  column whose name is an ordinary word, a unit no word of the column
  bears, a clause saying the opposite), so none is allowed.
- **"none of the" names the rows right after it.** "None" followed by
  "of", one word of NONE_OF_DETERMINERS and the table's row word ("none
  of the orders") names those rows, as "no orders" does.
- **Claims of none and of every row need the same support**: "none" words,
  the universal words (all, every, each, both, neither, "none of", "any
  of"), the words for the rows a statement does not cite (OTHER_ROWS_WORDS:
  "the rest", remaining, other, else, "the only", alone, always, ..., and
  "Only" opening a sentence) and any cited total or count of 0 all need a
  total of 0 from a read filtered by a column, with nothing uncompared and
  no empty column. The honest way to say "every review is open" is "No
  review is closed", from a read filtered on status = closed whose total
  is 0. Since #694 a text statement can't cite that total, so these words
  are always refused in text: a count statement on that read says it.
- **A claim that something is missing fails closed (#707).** A statement
  the model writes that says something is not so, is missing, is left out
  or is all there is (NEGATION_WORDS: not, never, without, missing, empty,
  unknown, only, just, except, pending, run out, ...; every word ending in "n't",
  whatever its apostrophe or spaces; "non" and "un" words; "-free"
  compounds) is a claim of none, and so always refused in text: "The data
  doesn't record any findings" citing only the appointment was a wrong
  answer accepted in scored round 1 on 64d4842, since the older none list
  had no "doesn't". Only a count statement of 0, whose sentence code
  writes, says there is none. Such a word is part of a cited value only
  inside a quote of the whole value, as whole words, when the value holds
  another word ('"Not started"'): a value written unquoted, or only
  "Missing", and a column name, lend it nothing, since any cell can be
  cited to borrow its words. "left out" beside a value holding
  LEFT_OUT_MARKER is the partner's own word, and the left-out rule asks
  for it; "run out" beside a cited cell of 0 is what that zero says (#716). The older none list is read everywhere, as before. After a try
  refused as a claim of none, the ask session shuts its last try to text
  (``text_statements=False``: every text statement is ``text_after_none``,
  #709), since the refusal pushed a true "holds no price" into a false
  "holds a price column" in scored round 1 on 193481f: a count statement
  or no answer are the only ways out.
- **Only an order statement orders rows (#713).** An order word ("next",
  "latest", "highest", "most", "best", any superlative ending in "est"),
  or a bound every row keeps to ("peaked at", "up to", "as low as", "3 or
  more", "and lower", "leads", "goes back to"), which is the highest or lowest value said
  another way, is ``order_in_text`` in a text statement, whatever it
  cites: code can't tell which column a text's order word is about, and
  two reviews of these lists broke them. An order statement says it
  (#711). "next" in a relative time ("next week") and "at least" are no
  order words.
- **A range is two order claims.** A range needs both ends, a sorted read
  each way (``superlative_unsupported``): a range word ("ranged
  from", "between", "varied"), or two numbers, dates or times joined by
  "to", "through", "until" or a dash ("3-6.5", "from Mon 2027-01-11 to Wed
  2027-01-13") when the statement says cells of one column from several
  rows. A range word over one row's own values ("Its range is 3-5", every
  fact a cell of that row) claims nothing about other rows.
- **Values from several rows of one column need each row named**
  (``rows_unnamed``): when the text says numbers, dates or times that are
  cells of one column from two or more rows, each of those rows needs
  another cited cell of its own that names it ("Fix login is due Mon
  2027-01-11 and Update docs Tue 2027-01-12"). "The scores are 3 and 6.5"
  names no row, so it reads as a claim about the scores. Whether a cell is
  said is read loosely, by the check's own parsers: digits with either
  sign, number words, ISO and written dates, and times with or without am
  or pm. Whether a cell names its row is read strictly: the number itself,
  a date it holds, or its text whole, word for word (in its own case when
  shorter than four characters, in any case otherwise).
  No other of those rows may share what the text matched ("open" on every
  row, or one written "January 2" for two years' rows, names none), and
  the values being compared name nothing. A row whose own text in that
  column (a date, a title) no other of those rows shares is named by it
  when another of its cells is given beside it ("Wed 2026-12-23 used 25.3
  kWh"); a bare number never names its row that way. A cell from the
  first row of a sorted read is named by its order, though it still counts toward a
  joined range. A joined range may carry units ("3 kWh to 6.5 kWh", "$3 to
  $6.5", "3% to 6.5%"). A range or a summary for one project is also held
  to the project rule, like an order word.
- **Nothing may describe the rows as a whole** (``summary_unsupported``):
  what they mostly, usually or on average are, a pattern, a trend, a rate
  ("per", "a day", "daily", "/day"), or a rough amount ("about 20", "~20",
  "20-ish"). No fact can show it.
- **A word of the newer lists inside a name is part of that name.** A word
  of OTHER_ROWS_WORDS, the bound, range and summary lists, or a word
  ending in "est", written inside the text of a cited value or of a cited
  cell's column name ("Auth spike", "3 hours remaining" from a column
  hours_remaining), or inside a phrase of CLAIM_WORD_EXCEPTIONS ("up to
  date"), is not a claim. Only a cell the read bears out counts: a column
  cited with a null value names nothing. So is a rough amount a cited value states word
  for word. The older lists (none, universal, order words) keep reading
  every word.
- **"No" that answers the question gives no count.** "No" starting a
  sentence with a mark right after it ("No, there are none", "No. There
  are none", or a dash set off by spaces: "No - there are none"; never a
  hyphen, as in "No-shows") is not a place that gives a count of 0, so only the "no
  orders" after it must name the rows. It is still a claim of none. After
  it, as after any sentence end, the next word starts a sentence; "No."
  anywhere else is the abbreviation ("No. 4").
- **A listed date may be written out.** Every ISO date in a listed value
  (a timestamp's too) lists its written forms: its month, full or short,
  and its day with no leading zero and an optional ordinal, in either
  order, with an optional year ("January 2", "2nd of Jan", "January 2,
  2027"). A written date is checked whole: it passes only if it names the
  month and day, and the year when it gives one, of a listed date, and is
  otherwise ``unlisted_date``. Its day is never a number of its own, so a
  stray "2" beside a listed 2027-01-02 is still unlisted, and never a count.
- **A weekday beside a full date must be the day that date falls on**
  (``weekday_mismatch``): right before an ISO date ("Tuesday 2027-01-04",
  "Tue, the 2027-01-04", "Tuesday (2027-01-04)") or a written one
  ("Tuesday, January 4, 2027", "Tuesday 4 January"), or in parentheses
  right after either ("2027-01-04 (a Tuesday)"). The calendar decides,
  even when a cited value carries the same wrong pairing: calendar truth
  beats a copied value. A written date with no year is paired only when it
  names exactly one listed date; anything else would be a guess. For the
  same reason a value lists the weekday written before one of its dates
  only when the calendar agrees, and a weekday rightly paired in the
  statement is listed by its date.

Known gaps, left to CH-6's test set:

- a wrong link between two correct facts, and advice phrased as fact:
  "Scores are rising" citing a row whose trend column says rising, or a
  range's ends taken from two columns of one row ("3 reviews are open"
  from a read that never filtered on status is closed by #694: a count is
  written from the read's own filters);
- a claim about many rows with none of Channel's words for one. Two
  reviews of the claim-word lists (after diagnostic round 1 on bfdb82a)
  closed many wordings each time and found more, the pattern the cutoff
  wording showed, so these are left to code-written claims instead:
  - a generic plural ("Reviews score 6.5", "Scores held at 6.5", "The
    scores were uniform at 6.5", "Everything scores 6.5");
  - a bound by a comparison word ("Scores stayed under 6.5", "did not go
    above", "at least 3", "3+", ">= 3", "just under", "north of");
  - words for the rows as a whole that no list holds ("commonly", "on the
    whole", "standard", "apiece", "across the board");
  - a comparison between two cited rows ("Monday used more than Tuesday");
- an order, bound or range word is met by any cited cell from the first
  row of a sorted read, not only one of the column it speaks of, and the
  number the statement says need not be that cell's; a read filtered
  before it was sorted meets it too, though it says nothing of the rows
  the filter left out;
- a claim word of the newer lists inside a cited value's text is read as
  part of that value, even where the statement generalises it ("Days were
  mostly sunny" from one row's "Mostly sunny");
- a relevant row the model never read;
- a project named by a word in no list, and a person's name in lower case;
- a name that starts a sentence, or follows "a.m." or another abbreviation
  not in Channel's list;
- absence said by a word in no list ("vacant", "awaiting", "little",
  "nowt"), or by a failure ("it fails on mobile");
- a cited value's own negation quoted whole but in another sense: any
  real cell, "Not recorded" from another column, can be cited and quoted
  ('its findings: "Not recorded"');
- "none" scoped by another filter than the one the statement names;
- order words too common to scan: first, last, top;
- "may" and "march" with no number beside them, and lower-case roman
  numerals;
- a web address broken up with spaces ("example .com");
- a relative time negated ("not due today") when the date fits the word;
- a statement that cites only the clock ("It is due today."): the clock
  says what today is, and nothing checks what is due;
- a weekday apart from its date ("2027-01-04, which is a Tuesday"), after
  it outside parentheses ("2027-01-04 Tuesday"), beside a date written
  with slashes, or beside a yearless date that names no one listed date:
  none is paired, so the calendar can't check it;
- the no-rows exception for a filtered, sorted or counted column rests on
  the partner calling every such column no row holds anything in empty,
  as §4.2 says it does: a partner that left one out would let a made-up
  column name pass as a name there;
- a column's words, like a listed value's, pass as names anywhere in the
  statement, not only where they name the column;
- UTC or GMT beside a time is checked only against whether some listed
  time is at offset zero, not the one beside it;
- am or pm in lower case apart from a time ("in the pm"): a lower-case
  word is never a name, so it claims a half of the day that no listed time
  checks.

Known right answers refused, by design:

- a statement that restates a read's filter value or threshold: no filter
  value of any kind is ever listed, since the model chose it, so "225 days
  used more than 20 kWh" (filtered on ``kwh > 20``) and "There are no
  orders from Zed Quill" (filtered on that customer) are both refused. A
  cutoff the person's question sets is said back by a count statement,
  which writes it from the filter ("225 days have kwh more than 20.").
  Otherwise say the number from a value the statement cites, or leave it
  out;
- "none of the other orders" and "none of the closed orders": only one
  word may stand between "none of" and the rows it names;
- any negation in text, even one the cited cells bear out (#707): "It
  isn't open; it is closed", "Its note is empty" citing a null note, "the
  number has been left out and cannot be shown", "It is due no later than
  Mon 2027-01-11", "It is just after lunch", and a value with a negation
  written unquoted ("It is Not started"). Say what the cells hold ("It is
  closed"), quote the value whole, or send a count statement of 0;
- any text statement on the last try after a claim of none was refused
  (#709), even one that passed on the first try;
- "the other review, Update docs" and "the rest score 3" refer to a cited
  row, and are refused as claims about the rows not cited; "2 reviews are
  open overall" is refused for "overall"; "Only 2 reviews are open" for
  "Only".

Every word list here is Channel's own (contract §3: Channel keeps its own
list of the general words), and lives in this module.
"""

from __future__ import annotations

import dataclasses
import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Any, cast

from channel.partner_ask.swap import Project

MAX_STATEMENTS = 8
MAX_FACTS = 16
MAX_TEXT_CHARS = 400
MAX_REASONS = 12
# The most characters outside the allowlist a shape reason names. It keeps one
# more, so its message can say there are others.
MAX_SHOWN_CHARACTERS = 4
# The most nodes one walk of a value or a cell visits. A JSON node takes at
# least one byte, so a tool answer within §4.4's 22,528 bytes can never
# reach it. It bounds a pathological value, and a cyclic one, which no JSON
# can make but a caller could.
MAX_WALK_NODES = 25_000

KINDS = ("cell", "total", "count", "clock")
CLOCK_FIELDS = ("now", "today", "weekday")
LEFT_OUT_MARKER = "[number left out]"  # §4.2: stands for a phone number

REASON_CODES = (
    "shape",
    "web_address",
    "markup",
    "unknown_read",
    "read_failed",
    "map_not_source",
    "fact_mismatch",
    "unlisted_number",
    "cutoff_form",
    "unlisted_date",
    "unlisted_name",
    "unlisted_quote",
    "count_noun",
    "at_least",
    "count_in_text",
    "count_unsure",
    "count_unwritable",
    "order_unwritable",
    "order_unsure",
    "none_unsupported",
    "text_after_none",
    "word_search_none",
    "superlative_unsupported",
    "order_in_text",
    "summary_unsupported",
    "rows_unnamed",
    "relative_day",
    "weekday_mismatch",
    "left_out_number",
    "incomplete_read",
    "unknown_project",
    "wrong_project",
    "project_total_unfiltered",
    "project_mention",
    "unresolved_generic",
    "offer",
)

# --- Channel's word lists ---------------------------------------------------------

# Channel owns this list: number words read as numbers. "one" is apart
# (ONE_WORD), because it is often a pronoun.
NUMBER_WORDS: Mapping[str, int] = MappingProxyType(
    {
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
        "eleven": 11,
        "twelve": 12,
        "thirteen": 13,
        "fourteen": 14,
        "fifteen": 15,
        "sixteen": 16,
        "seventeen": 17,
        "eighteen": 18,
        "nineteen": 19,
        "twenty": 20,
        "thirty": 30,
        "forty": 40,
        "fifty": 50,
        "sixty": 60,
        "seventy": 70,
        "eighty": 80,
        "ninety": 90,
    }
)
# Channel owns this word: the number 1, unless a word of ONE_DETERMINERS sits
# right before it ("the next one", "this one").
ONE_WORD = "one"
# Channel owns this list: words after which "one" is a pronoun, not 1.
ONE_DETERMINERS = (
    "the",
    "this",
    "that",
    "which",
    "any",
    "another",
    "each",
    "every",
    "other",
    "next",
    "last",
    "latest",
    "earliest",
    "newest",
    "oldest",
    "first",
    "same",
)
# Channel owns this list: count words, read as the number they name.
COUNT_WORDS: Mapping[str, int] = MappingProxyType({"single": 1, "pair": 2, "couple": 2})
# Channel owns this list: how many times, read as numbers.
TIMES_WORDS: Mapping[str, int] = MappingProxyType({"twice": 2, "thrice": 3})
# Channel owns this list: ordinal words, read as numbers (2 to 31, with the
# compound forms such as "twenty-first"). "first" is not here: it is too
# common to read as the number 1.
ORDINAL_WORDS: Mapping[str, int] = MappingProxyType(
    {
        "second": 2,
        "third": 3,
        "fourth": 4,
        "fifth": 5,
        "sixth": 6,
        "seventh": 7,
        "eighth": 8,
        "ninth": 9,
        "tenth": 10,
        "eleventh": 11,
        "twelfth": 12,
        "thirteenth": 13,
        "fourteenth": 14,
        "fifteenth": 15,
        "sixteenth": 16,
        "seventeenth": 17,
        "eighteenth": 18,
        "nineteenth": 19,
        "twentieth": 20,
        "thirtieth": 30,
    }
)
# Channel owns this list: words for a share or a multiple, which no listed
# number can show. Each is an unlisted number unless a listed text value
# holds that word.
UNLISTABLE_NUMBER_WORDS = ("half", "majority", "minority", "double", "triple")
# Channel owns this list: words that render a count of 0.
ZERO_WORDS = ("no", "zero", "none")
# Channel owns these lists: words right before a number that make it a
# cutoff, by the ``where`` op each means, and words that make a question set
# no cutoff at all ("no more than 20", "didn't go over 20"). A cutoff the
# person's question sets may be said back only in one fixed wording (see the
# module docstring).
CUTOFF_WORDS: Mapping[str, str] = MappingProxyType(
    {
        "more than": ">",
        "greater than": ">",
        "over": ">",
        "above": ">",
        "at least": ">=",
        "less than": "<",
        "fewer than": "<",
        "under": "<",
        "below": "<",
    }
)
CUTOFF_TURNS = (
    "no",
    "not",
    "never",
    "none",
    "nothing",
    "neither",
    "nor",
    "without",
    "except",
    "excluding",
    "exclude",
    "apart",
    "besides",
    "other",
    "outside",
    "fail",
    "fails",
    "failed",
    "cannot",
    "dont",
    "doesnt",
    "didnt",
    "isnt",
    "arent",
    "wasnt",
    "werent",
    "hasnt",
    "havent",
    "hadnt",
    "wont",
    "cant",
    "couldnt",
    "wouldnt",
    "shouldnt",
)
# Channel owns this list: words a column's name may not hold for the fixed
# wording to name it, since spelled out in the sentence they would turn it
# around or add a claim ("floor_no more than 20" reads as at most 20).
CUTOFF_COLUMN_STOPS = frozenset(
    {
        *CUTOFF_TURNS,
        *(word for phrase in CUTOFF_WORDS for word in phrase.split()),
        "or",
        "and",
        "most",
        "all",
        "every",
        "each",
        "any",
        "only",
        "zero",
    }
)
# Words after a number that give it no unit a column could bear.
_NO_UNIT_WORDS = frozenset({"degree", "degrees", "deg"})
# Channel owns this list: the words that may follow "none of" before the rows
# it names ("none of the orders").
NONE_OF_DETERMINERS = ("the", "your", "my", "our")
# Channel owns these lists: magnitude words. Each is an unlisted number unless
# a listed text value holds that word. The scale words count anywhere ("a
# hundred", "hundreds of"); the short suffixes only right after a number
# ("40 k"), since alone they are ordinary letters. Vague words such as
# "several", "many", "few" and "a lot of" are not numbers, and stay allowed.
SCALE_WORDS = (
    "hundred",
    "thousand",
    "million",
    "billion",
    "trillion",
    "dozen",
    "hundreds",
    "thousands",
    "millions",
    "billions",
    "trillions",
    "dozens",
)
SCALE_SUFFIXES = ("k", "m", "bn")

# Channel owns this list: words that claim there is none. They are read
# anywhere in a statement, inside a cited value too. NEGATION_WORDS below
# reads more ("it isn't open").
NONE_TRIGGERS = (
    "no",
    "none",
    "nothing",
    "zero",
    "not any",
    "not a single",
    "neither",
    "nor",
    "nobody",
    "no one",
    "never",
    "none of",
    "without",
    "lacks",
    "lacking",
    "there isn't",
    "there aren't",
    "there wasn't",
    "there weren't",
    "isn't any",
    "aren't any",
    "weren't any",
    "there are no",
    "there were no",
)
# Channel owns this list: uses of "no" that are a bound, not a claim of none.
# "no longer" is not here: it claims a change over time, which one read
# can't support, so it is read as a claim of none.
NONE_EXCEPTIONS = ("no later than", "no more than", "no less than")
# Channel owns this list: words that say something is not so, is missing, is
# left out or is all there is (#707). A statement the model writes holding one
# is a claim of none, which fails closed: a text statement can't cite a total
# (#694), so only a count statement of 0, written by code, says there is none.
# Read too, whatever the apostrophe and with spaces around it: every word
# ending in "n't"; every word of three letters or more after "non" and "un"
# ending in ed, ing, able or ible ("nonexistent", "unassigned"), but "under"
# words, "united" and "unified"; and every "-free" compound. Unlike
# NONE_TRIGGERS, a word is not read inside the quote of a cited value that
# holds another word ('"Not started"'), and there are no NONE_EXCEPTIONS.
# "left out" within three words after "number" is not read when a cited
# value holds LEFT_OUT_MARKER: the partner says so, and the left-out rule
# asks for those words.
NEGATION_WORDS = (
    "no",
    "not",
    "non",
    "none",
    "nothing",
    "nobody",
    "no one",
    "nowhere",
    "never",
    "neither",
    "nor",
    "nil",
    "zero",
    "cannot",
    "without",
    "lack",
    "lacks",
    "lacked",
    "lacking",
    "missing",
    "absent",
    "absence",
    "empty",
    "blank",
    "unknown",
    "unavailable",
    "unrecorded",
    "unlisted",
    "unset",
    "unpaid",
    "unread",
    "unmet",
    "unsent",
    "yet to",
    "still to",
    "free of",
    "devoid",
    "null",
    "nada",
    "zilch",
    "naught",
    "hardly",
    "gone",
    "w/o",
    # the same, without the apostrophe
    "doesnt",
    "dont",
    "didnt",
    "isnt",
    "arent",
    "wasnt",
    "werent",
    "hasnt",
    "havent",
    "hadnt",
    "cant",
    "couldnt",
    "wouldnt",
    "shouldnt",
    "wont",
    "aint",
    "mustnt",
    "neednt",
    "nothin",
    # all there is
    "only",
    "just",
    "merely",
    "simply",
    "solely",
    "exclusively",
    "limited to",
    "that's it",
    "that is it",
    "that's all",
    "that is all",
    # left out
    "except",
    "excluding",
    "apart from",
    "other than",
    "besides",
    "instead of",
    "outside",
    "omit",
    "omits",
    "omitted",
    "omitting",
    "left out",
    "leave out",
    "leaves out",
    "leaving out",
    "skip",
    "skips",
    "skipped",
    "skipping",
    "fail to",
    "fails to",
    "failed to",
    "failing to",
    "silent",
    "pending",
    "outstanding",
    # none left (#716): passes beside a cited cell of 0, which says so
    "run out",
    "runs out",
    "ran out",
    "running out",
)
# Channel owns this list: words that claim something of every row. They need
# the same support as a claim of none.
UNIVERSAL_WORDS = ("all", "every", "each", "both", "neither", "none of", "any of")
# Channel owns this list: words that claim something of the rows a statement
# does not cite ("the rest", "the only one"). They need the same support as a
# claim of none. Like every list below, a word of it inside the text of a
# cited value or a cited cell's column name is part of that name ("3 hours
# remaining" from a column hours_remaining), not a claim.
OTHER_ROWS_WORDS = (
    "the rest",
    "rest of",
    "remaining",
    "remainder",
    "leftover",
    "leftovers",
    "other",
    "others",
    "else",
    "besides",
    "unlike",
    "the only",
    "only one",
    "the sole",
    "alone",
    "solely",
    "exclusively",
    "always",
    "throughout",
)

# Channel owns these lists: words that claim an order. Ascending means
# smallest or earliest first; descending means largest or latest first.
# The undirected words take the first row of a read sorted either way.
ASCENDING_WORDS = (
    "next",
    "earliest",
    "soonest",
    "oldest",
    "lowest",
    "smallest",
    "fewest",
    "minimum",
    "min",
    "shortest",
    "least recent",
)
# Channel owns these lists: a bound every row keeps to, or a word for the
# highest or lowest ("peaked at", "as low as", "3 or more", "leads"). Each is
# the highest or lowest value said another way, so it needs the same support.
ASCENDING_BOUND_WORDS = (
    "bottomed out",
    "bottoms out",
    "bottom out",
    "bottoming out",
    "as low as",
    "as little as",
    "as few as",
    "as early as",
    "no less than",
    "no fewer than",
    "no earlier than",
    "or more",
    "or higher",
    "or above",
    "or over",
    "or greater",
    "or later",
    "and more",
    "and higher",
    "and above",
    "and over",
    "and up",
    "and later",
    "a low of",
    "the low was",
    "the low is",
    "lows",
    # the earliest, said as how far back the rows go (#716)
    "goes back to",
    "go back to",
    "going back to",
    "went back to",
    "dates back to",
    "date back to",
    "dating back to",
    "dated back to",
)
DESCENDING_WORDS = (
    "latest",
    "newest",
    "most recent",
    "highest",
    "largest",
    "biggest",
    "greatest",
    "maximum",
    "max",
    "longest",
    "farthest",
    "furthest",
)
DESCENDING_BOUND_WORDS = (
    "peak",
    "peaks",
    "peaked",
    "peaking",
    "topped out",
    "tops out",
    "top out",
    "topping out",
    "maxed out",
    "maxes out",
    "spike",
    "spikes",
    "spiked",
    "spiking",
    "up to",
    "as high as",
    "as much as",
    "as many as",
    "as late as",
    "no more than",
    "no later than",
    "or less",
    "or fewer",
    "or lower",
    "or below",
    "or under",
    "or earlier",
    "exceed",
    "exceeds",
    "exceeded",
    "exceeding",
    "and less",
    "and fewer",
    "and lower",
    "and below",
    "and under",
    "and earlier",
    "capped",
    "cap of",
    "a high of",
    "the high was",
    "the high is",
    "highs",
    "tops",
    "topped",
    "leads",
    "unmatched",
    "unrivaled",
    "unrivalled",
    "unbeaten",
)
# Channel owns this list: words for a place in an order, either way.
EITHER_WAY_BOUND_WORDS = ("runner-up", "runner up", "second place", "last place")
# Channel owns this list: words that say where the values of many rows start
# and end. A range needs both ends: the first row of a read sorted each way.
RANGE_WORDS = (
    "range",
    "ranges",
    "ranged",
    "ranging",
    "span",
    "spans",
    "spanned",
    "spanning",
    "between",
    "vary",
    "varies",
    "varied",
    "varying",
    "fluctuate",
    "fluctuates",
    "fluctuated",
    "fluctuating",
    "anywhere from",
)
EITHER_WAY_WORDS = (
    "best",
    "worst",
    "nearest",
    "most",
    "least",
    "than any",
    "than all",
    "any other",
)
# Channel owns this list: words that describe the rows as a whole (what they
# mostly or on average are, a pattern, a trend, a rate, a rough amount). No
# fact can show that, so a statement holding one is refused. "rose" is read
# only in lower case (SUMMARY_LOWER_CASE), so a person named Rose is not a trend.
SUMMARY_WORDS = (
    "mostly",
    "usually",
    "usual",
    "typically",
    "typical",
    "generally",
    "in general",
    "normally",
    "often",
    "rarely",
    "seldom",
    "sometimes",
    "frequently",
    "regularly",
    "occasionally",
    "largely",
    "mainly",
    "primarily",
    "predominantly",
    "on average",
    "average",
    "averages",
    "averaged",
    "averaging",
    "median",
    "pattern",
    "patterns",
    "cycle",
    "cycles",
    "cycled",
    "cycling",
    "cyclical",
    "repeating",
    "repeats",
    "trend",
    "trends",
    "trending",
    "rising",
    "rises",
    "risen",
    "falling",
    "fell",
    "fallen",
    "increasing",
    "increases",
    "increased",
    "decreasing",
    "decreases",
    "decreased",
    "growing",
    "grows",
    "grew",
    "declining",
    "declines",
    "declined",
    "steady",
    "steadily",
    "stable",
    "consistent",
    "consistently",
    "overall",
    "tend",
    "tends",
    "tended",
    "notable",
    "notably",
    "unusual",
    "unusually",
    "outlier",
    "outliers",
    "approximately",
    "the mean",
    "mean of",
    "per",
    "roughly",
    "or so",
    "avg",
    "as a rule",
    "by and large",
    "routinely",
    "ordinarily",
    "chiefly",
    "norm",
    "normal",
    "par",
    "rise",
    "climb",
    "climbs",
    "climbed",
    "climbing",
    "increase",
    "increasingly",
    "grow",
    "jump",
    "jumps",
    "jumped",
    "jumping",
    "improve",
    "improves",
    "improved",
    "improving",
    "decrease",
    "decline",
    "drop",
    "drops",
    "dropped",
    "dropping",
    "dip",
    "dips",
    "dipped",
    "dipping",
    "plateau",
    "plateaus",
    "plateaued",
    "hover",
    "hovers",
    "hovered",
    "hovering",
    "worsen",
    "worsened",
    "worsening",
    "per day",
    "per week",
    "per month",
    "per year",
    "per hour",
    "a day",
    "a week",
    "a month",
    "a year",
    "an hour",
    "daily",
    "weekly",
    "monthly",
    "yearly",
    "hourly",
    "annually",
)
SUMMARY_LOWER_CASE = ("rose",)
# A rough amount: one of these right before a number, in digits or in words.
ROUGH_WORDS = ("about", "around", "close to", "some", "near", "nearly", "almost", "approx")
# Channel owns this list: a count said in words. Only a count statement may
# give a count (#694), so a text statement saying one is refused.
COUNT_PHRASES = (
    "a couple",
    "a few",
    "several",
    "many",
    "a handful",
    "handful of",
    "dozens",
    "numerous",
    "multiple",
    "a number of",
    "a lot of",
    "lots of",
    "plenty of",
    "a bunch of",
    "few",
    "countless",
    "various",
    "myriad",
    "innumerable",
    "tons of",
    "loads of",
    "heaps of",
    "bunches of",
    "number of",
    "numbers of",
    "slew of",
    "host of",
    "ton of",
    "multitude of",
    "plethora of",
    "great deal of",
    "plenty",
    "hardly any",
    "scarcely any",
    "barely any",
    "a lone",
    "a single",
    "the lone",
    "the single",
    "another",
)
# Channel owns this list: words that give a count when the table's row word
# follows within two words ("some reviews", "the one open review"), as any
# number does.
COUNTING_BEFORE_ROWS = ("one", "lone", "single", "some", "few", "another", "both")
# Channel owns this list: phrases that hold a word of the lists above and
# claim nothing of the rows ("up to date").
CLAIM_WORD_EXCEPTIONS = ("up to date", "dropped off", "drop off", "drops off", "as per")
# Channel owns this list: words ending in "est" that are not superlatives.
# Every other word of three letters or more before "est" is read as one
# ("strongest", "busiest"), and needs a read sorted either way.
EST_EXCEPTIONS = (
    "arrest",
    "attest",
    "behest",
    "bequest",
    "conquest",
    "contest",
    "detest",
    "digest",
    "divest",
    "earnest",
    "forest",
    "harvest",
    "honest",
    "inquest",
    "interest",
    "invest",
    "manifest",
    "midwest",
    "modest",
    "northwest",
    "priest",
    "protest",
    "request",
    "southwest",
    "suggest",
    "tempest",
    "unrest",
)

# Channel owns these lists: time relative to a read's clock. Days by offset
# (the longest phrase wins, so "day after tomorrow" is not "tomorrow"); weeks
# as the ISO week (Monday first) of today plus an offset in days; and the
# words for before today.
RELATIVE_DAYS: Mapping[str, int] = MappingProxyType(
    {
        "today": 0,
        "tonight": 0,
        "tomorrow": 1,
        "yesterday": -1,
        "day after tomorrow": 2,
        "day before yesterday": -2,
    }
)
RELATIVE_WEEKS: Mapping[str, int] = MappingProxyType(
    {"this week": 0, "next week": 7, "last week": -7}
)
PAST_DUE_WORDS = ("overdue", "past due")
# Channel owns this list: times no listed date can show. Each is refused.
VAGUE_TIMES = (
    "ago",
    "from now",
    "from today",
    "this month",
    "next month",
    "last month",
    "this year",
    "soon",
    "recently",
    "noon",
    "midnight",
    "this morning",
    "this afternoon",
    "this evening",
)

# Channel owns this list: weekday names and the short form dates carry (§4.2).
WEEKDAYS: Mapping[str, str] = MappingProxyType(
    {
        "monday": "mon",
        "tuesday": "tue",
        "wednesday": "wed",
        "thursday": "thu",
        "friday": "fri",
        "saturday": "sat",
        "sunday": "sun",
    }
)
# Channel owns these lists: month names, which are dates no listed value
# writes. "may", "march" and "mar" are ordinary words too, so they are months
# only with a number right beside them ("March 4", "4 may", "march 4th").
MONTH_WORDS = (
    "january",
    "february",
    "april",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
    "jan",
    "feb",
    "apr",
    "jun",
    "jul",
    "aug",
    "sep",
    "sept",
    "oct",
    "nov",
    "dec",
)
AMBIGUOUS_MONTHS = ("may", "march", "mar")
# Channel owns these lists: the weekday written beside a full date, as its day
# of the week (Monday 0), and every month word as its number. Beside a date,
# every case counts: "sat 2027-01-09" is a pairing, not the verb.
WEEKDAY_NUMBERS: Mapping[str, int] = MappingProxyType(
    {
        "monday": 0,
        "mon": 0,
        "tuesday": 1,
        "tue": 1,
        "tues": 1,
        "wednesday": 2,
        "wed": 2,
        "weds": 2,
        "thursday": 3,
        "thu": 3,
        "thur": 3,
        "thurs": 3,
        "friday": 4,
        "fri": 4,
        "saturday": 5,
        "sat": 5,
        "sunday": 6,
        "sun": 6,
    }
)
MONTH_NUMBERS: Mapping[str, int] = MappingProxyType(
    {
        "january": 1,
        "jan": 1,
        "february": 2,
        "feb": 2,
        "march": 3,
        "mar": 3,
        "april": 4,
        "apr": 4,
        "may": 5,
        "june": 6,
        "jun": 6,
        "july": 7,
        "jul": 7,
        "august": 8,
        "aug": 8,
        "september": 9,
        "sep": 9,
        "sept": 9,
        "october": 10,
        "oct": 10,
        "november": 11,
        "nov": 11,
        "december": 12,
        "dec": 12,
    }
)
# Channel owns this list: all-capital abbreviations that are never names, in
# exactly this case ("Eta" is still a name). UTC and GMT also name a time
# zone, so they are checked as one (ZONE_WORDS) before they could be names.
# AM and PM are not here: after a time the time rule reads them, and alone
# they are names.
ABBREVIATIONS = frozenset({"ETA", "ID", "OK", "UTC", "GMT"})
# Channel owns this list: time zones a statement may name, in any case. Each
# claims a time at offset zero, so it needs a listed time there, or a listed
# value holding the word.
ZONE_WORDS = ("utc", "gmt")
# Channel owns this list: the units a degree sign may carry, right after it
# or one space on ("58.9°F", "58.9° C"). Anywhere else they are names.
DEGREE_UNITS = ("C", "F")
# Channel owns this list: abbreviations whose dot does not end a sentence.
NOT_SENTENCE_ENDS = ("e.g.", "i.e.", "etc.", "vs.", "approx.", "Mr.", "Ms.", "Mrs.", "Dr.", "No.")
# Channel owns this list: pronouns that carry an earlier statement's project.
PRONOUNS = ("it", "its", "they", "their", "them", "these", "those")

# Channel owns this list: general words for "this project" (contract §3).
# They name the project whose stations hold the request's station.
GENERIC_PROJECT_PHRASES = (
    "the app",
    "this app",
    "the project",
    "this project",
    "the site",
    "this site",
    "the product",
    "this product",
)

# Channel owns these lists: an answer that offers to look further instead of
# looking. An offer is one of the phrases; or a subject and a modal, up to
# three words, then an action verb ("I can also check", "we'd be happy to
# review"); or the same asked as a question ("should we look"), or "let me"
# and a verb.
OFFER_PHRASES = (
    "would you like",
    "do you want",
    "want me to",
    "shall I",
    "should I",
    "happy to",
    "glad to",
    "let me know",
    "if you'd like",
    "if you want",
    "feel free to ask",
)
OFFER_SUBJECTS = ("I", "we")
OFFER_MODALS = (
    "can",
    "could",
    "will",
    "'ll",
    "would",
    "'d",
    "am happy to",
    "'d be happy to",
    "am glad to",
    "am able to",
    "are happy to",
    "are glad to",
    "are able to",
)
OFFER_QUESTION_MODALS = ("can", "could", "shall", "should", "will", "would", "may")
OFFER_VERBS = (
    "check",
    "look",
    "search",
    "find",
    "dig",
    "investigate",
    "pull",
    "get",
    "fetch",
    "explore",
    "review",
    "read",
    "see",
    "show",
    "list",
)

# Channel owns this list: the non-ASCII marks a statement may use, the degree
# sign among them. The no-break space reads as a space.
TYPOGRAPHIC_MARKS = "\u2018\u2019\u201c\u201d\u2013\u2014\u2026\u00a0\u00b0"
# Channel owns this list: default-ignorable code points refused outright,
# letters and marks among them (fillers, variation selectors, tags).
DEFAULT_IGNORABLE = (
    (0x034F, 0x034F),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFFA0, 0xFFA0),
    (0xE0000, 0xE0FFF),
)

# --- patterns ---------------------------------------------------------------------

# A letter or digit may not sit right next to a matched word.
_WORD_BEFORE = r"(?<![^\W_])"
_WORD_AFTER = r"(?![^\W_])"
# A general project phrase must not run on into a hyphenated word: "the
# project-a" names project-a, not the hinted project.
_GENERIC_BEFORE = r"(?<![\w-])"
_GENERIC_AFTER = r"(?![\w-])"


def _phrase(phrase: str) -> str:
    """A pattern for ``phrase``: any run of spaces between words, either apostrophe."""
    return r"\s+".join(re.escape(word).replace("'", "['’]") for word in phrase.split())


def _any_of(
    phrases: Sequence[str], before: str = _WORD_BEFORE, after: str = _WORD_AFTER
) -> re.Pattern[str]:
    longest_first = sorted(phrases, key=len, reverse=True)
    body = "|".join(_phrase(phrase) for phrase in longest_first)
    return re.compile(f"{before}(?:{body}){after}", re.IGNORECASE)


def _combining_marks() -> str:
    """A character class body for every combining mark (Mn, Mc) in planes 0 and 1.

    Python's ``\\w`` leaves them out, so without them a mark that NFKC does
    not compose would split a word in two ("high" and "est").
    """
    ranges: list[tuple[int, int]] = []
    for code in range(0x20000):
        if unicodedata.category(chr(code)) in ("Mn", "Mc"):
            if ranges and ranges[-1][1] == code - 1:
                ranges[-1] = (ranges[-1][0], code)
            else:
                ranges.append((code, code))
    return "".join(f"{re.escape(chr(low))}-{re.escape(chr(high))}" for low, high in ranges)


_WORD_CHAR = rf"(?:[^\W_]|[{_combining_marks()}])"
_WORD = rf"[^\W_]{_WORD_CHAR}*(?:['’][^\W_]{_WORD_CHAR}*)*"
_READ_ID = re.compile(r"r[0-9]+")

_WEB = re.compile(
    "|".join(
        (
            r"[a-z][a-z0-9+.-]*://",  # a scheme
            r"mailto:",
            r"www\.",
            r"[^\s@]+@[^\s@]+\.[^\s@]+",  # an email
            # a dotted host whose last label is letters, or a punycode label;
            # 6.5 and 1.2.3 end in digits, so they are numbers
            r"(?<![\w-])(?:[\w-]+\.)+(?:[^\W\d_]{2,}|xn--[\w-]*)(?![\w-])",
            # a dotted host holding a letter, with a path
            r"(?<![\w.-])(?=[\w.-]*[^\W\d_])[\w-]+(?:\.[\w-]+)+/",
            # a host with a port; it starts with a letter, so 9:30 is a time
            r"(?<![\w.-])[^\W\d_][\w-]*(?:\.[\w-]+)*:\d+",
            r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\.?\d)",  # IPv4
            r"\[[0-9a-f.]*:[0-9a-f.]*:[0-9a-f.:]*\]",  # bracketed IPv6
            r"[\w-]+\s*(?:\[\.\]|\(\.\))\s*[\w-]+",  # example[.]com
            r"(?<![\w-])[\w-]+\s+dot\s+[^\W\d_]{2,}(?![\w-])",  # example dot com
        )
    ),
    re.IGNORECASE,
)
_MARKUP = re.compile(
    "|".join(
        (
            r"<(?:[^\W\d_]|[/!])",  # a tag
            r"\*\*",
            r"__",
            r"~~",
            r"`",
            r"\]\(",
            r"(?<![^\W_])\*[^\W_][^*]*?(?<![\s*])\*(?![^\W_])",  # *word*
            r"(?<![^\W_])_[^\W_][^_]*?(?<![\s_])_(?![^\W_])",  # _word_
            r"\|[^|]*\|",  # a table row
            r"&[a-zA-Z]+;|&#\d+;",  # an HTML entity
            "\u2022",  # a bullet
            r"^\s*(?:#|>|- |\* |\+ |1\. )",  # a heading, quote or list line
        )
    )
)

_QUOTE = re.compile(r'"[^"]*"|“[^”]*”|‘[^’]*’')

# Tokens, in the order they are tried at each place: dates first, then
# times, then numbers, so a date's or a time's parts are never numbers.
_DATE = (
    r"(?<!\d)\d{4}-\d{2}-\d{2}"
    r"(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?(?!\d)"
)
_TIME = r"(?<![\d:])\d{1,2}:\d{2}(?::\d{2})?(?![\d:])"
_TENS: Mapping[str, int] = MappingProxyType(
    {word: value for word, value in NUMBER_WORDS.items() if value >= 20}
)
_UNITS: Mapping[str, int] = MappingProxyType(
    {
        **{word: value for word, value in NUMBER_WORDS.items() if value < 10},
        "one": 1,
        "first": 1,
        **{word: value for word, value in ORDINAL_WORDS.items() if value < 10},
    }
)
# "twenty-one", "thirty-first": one number.
_COMPOUND = rf"(?i:{_WORD_BEFORE}(?:{'|'.join(_TENS)})-(?:{'|'.join(_UNITS)}){_WORD_AFTER})"
# A leading minus is part of the number when nothing alphanumeric sits right
# before it: "-5" is minus five, "3-5" is 3 and 5. A number never runs on
# into ":digits", which is a time ("-05:00" is an offset, not -5).
_NUMBER = (
    rf"(?:{_WORD_BEFORE}-)?{_WORD_BEFORE}(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?%?"
    rf"{_WORD_AFTER}(?!:\d)"
)
_TOKEN = re.compile(
    rf"(?P<date>{_DATE})|(?P<time>{_TIME})|(?P<compound>{_COMPOUND})"
    rf"|(?P<number>{_NUMBER})|(?P<word>{_WORD})"
)
_WORD_RE = re.compile(_WORD)
_FIRST_WORD = re.compile(r"[^\W_]")
_AFTER_SENTENCE_END = re.compile(r"[.!?][\"”’]?\s+$")
_NOT_SENTENCE_END = re.compile(
    _WORD_BEFORE
    + "(?:"
    + "|".join(re.escape(word[:-1]) for word in NOT_SENTENCE_ENDS)
    + r")\.[\"”’]?\s+$",
    re.IGNORECASE,
)
_I_FORM = re.compile(r"I(?:['’](?:m|ve|ll|d))?")
_POSSESSIVE = re.compile(r"['’]s$", re.IGNORECASE)
_APOSTROPHE = re.compile(r"['’]")
# A date inside a value, for the relative-time rules. ASCII digits only, so
# date.fromisoformat sees exactly YYYY-MM-DD.
_ISO_DATE = re.compile(r"(?<![0-9])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])")
# A listed date with its weekday (§4.2: "Mon 2027-01-04"), case-folded.
_DATED_WEEKDAY = re.compile(
    r"(?<![^\W_])(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?\s+([0-9]{4}-[0-9]{2}-[0-9]{2})"
)
# A date written out: a month word and a day, in either order, with an
# optional ordinal ("2nd") and an optional year ("January 2, 2027", "the 2nd
# of January"). A date never runs on into a letter, a digit, or a mark then a
# digit, so "January 2.5" and "Jan 2,3" are no dates. Group names: month,
# day, ordinal and year, 1 for month first and 2 for day first.
#
# Every separator here, and in the weekday pairings below, is optional or a
# whitespace run, and no two quantifiers that can both take whitespace sit
# side by side without a required character between them, so a failed match
# backs off once through a whitespace run: linear.
_MONTH_WORD = "|".join(sorted(MONTH_NUMBERS, key=len, reverse=True))
_WEEKDAY_WORD = "|".join(sorted(WEEKDAY_NUMBERS, key=len, reverse=True))
_DATE_END = r"(?![^\W_]|[.,:/-]?[0-9])"
_WRITTEN_DATE_BODY = (
    rf"{_WORD_BEFORE}(?P<m1>{_MONTH_WORD})\.?\s+(?P<d1>[0-9]{{1,2}})(?P<o1>st|nd|rd|th)?"
    rf"(?:(?:\s*,\s*|\s+)(?P<y1>[0-9]{{4}}))?{_DATE_END}"
    rf"|{_WORD_BEFORE}(?<![0-9][.,:/-])(?P<d2>[0-9]{{1,2}})(?P<o2>st|nd|rd|th)?\s+(?:of\s+)?"
    rf"(?P<m2>{_MONTH_WORD})\.?(?:(?:\s*,\s*|\s+)(?P<y2>[0-9]{{4}}))?{_DATE_END}"
)
_WRITTEN_DATE = re.compile(_WRITTEN_DATE_BODY, re.IGNORECASE)
# A full date beside a weekday (see the module docstring): ISO, or written.
_FULL_DATE = (
    r"(?:(?<![0-9])(?P<iso>[0-9]{4}-[0-9]{2}-[0-9]{2})(?![0-9])" + f"|{_WRITTEN_DATE_BODY})"
)
_WEEKDAY_THEN_DATE = re.compile(
    rf"{_WORD_BEFORE}(?P<wd>{_WEEKDAY_WORD}){_WORD_AFTER}\.?(?:\s*,)?\s*(?:the\s+)?(?:\(\s*)?"
    + _FULL_DATE,
    re.IGNORECASE,
)
_DATE_THEN_WEEKDAY = re.compile(
    _FULL_DATE
    + r"(?:T[0-9:.]+(?:Z|[+-][0-9]{2}:[0-9]{2})?)?\s*\(\s*(?:an?\s+)?"
    + rf"(?P<wd>{_WEEKDAY_WORD}){_WORD_AFTER}",
    re.IGNORECASE,
)
# The clock part of a datetime: 2027-01-04T09:30:00-05:00 lists 09:30:00 and
# never its offset.
_CLOCK_IN_DATE = re.compile(r"T(\d{2}):(\d{2})(?::(\d{2}))?")
# am or pm right after a time: "9:30 pm", "9:30p.m.", "12:15 AM".
_AM_PM = re.compile(r"\s*([ap])\.?\s?m\.?(?![^\W_])", re.IGNORECASE)
_ASCII_DIGIT = re.compile(r"[0-9]")
_NON_ASCII = re.compile(r"[^\x00-\x7f]")
_PROJECT_SEPARATORS = re.compile(r"[\s\-_.]+")
_SEPARATOR = "\x00"  # between listed values read as one text

_NONE = _any_of(NONE_TRIGGERS)
# Every mark a model may write for an apostrophe, as "'": the negation rule
# reads a copy of the text with them so, the same length as the text.
_AS_APOSTROPHE = str.maketrans(
    dict.fromkeys("\u2018\u2019\u02bc\u02bb`\u00b4\u2032\uff07\ua78c", "'")
)
_NEGATION = re.compile(
    _WORD_BEFORE
    + "(?:"
    + "|".join(_phrase(p) for p in sorted(NEGATION_WORDS, key=len, reverse=True))
    + r"|[^\W_]*n\s*'+\s*t"  # "isn't", "does n't", "doesn' t"
    + r"|non[^\W_]{3,}"
    + r"|un(?!der|ited|ified)[^\W_]{2,}(?:ed|ing|able|ible)"
    + r"|[^\W_]+-free"
    + ")"
    + _WORD_AFTER,
    re.IGNORECASE,
)
_WORD_CHARACTER = re.compile(r"[^\W_]")
# The forms of "run out", which a cited cell of 0 backs (see NEGATION_WORDS).
_RUN_OUT = re.compile(r"(?:run|runs|ran|running)\s+out", re.IGNORECASE)
# "number" and at most three words, right before a "left out" (see NEGATION_WORDS).
_NUMBER_BEFORE = re.compile(r"(?<![^\W_])number(?:\s+[^\W_]+){0,3}\s+\Z", re.IGNORECASE)
_NO_EXCEPTION_AFTER = re.compile(
    r"\s+(?:"
    + "|".join(_phrase(p.split(maxsplit=1)[1]) for p in NONE_EXCEPTIONS)
    + ")"
    + _WORD_AFTER,
    re.IGNORECASE,
)
_WORD_SEARCH_FORM = re.compile(
    r"i\s+found\s+no\s+row\s+that\s+says\s+(?P<quote>\"[^\"]*\"|“[^”]*”)\s*\.?",
    re.IGNORECASE,
)
_UNIVERSAL = _any_of(UNIVERSAL_WORDS)
_ASCENDING = _any_of(ASCENDING_WORDS)
_DESCENDING = _any_of(DESCENDING_WORDS)
_EITHER_WAY = _any_of(EITHER_WAY_WORDS)


def _hyphened_any_of(phrases: Sequence[str], after: str = _WORD_AFTER) -> re.Pattern[str]:
    """As _any_of, with spaces or hyphens between a phrase's words ("up-to")."""
    longest_first = sorted(phrases, key=len, reverse=True)
    body = "|".join(
        r"[\s-]+".join(re.escape(word) for word in phrase.replace("-", " ").split())
        for phrase in longest_first
    )
    return re.compile(f"{_WORD_BEFORE}(?:{body}){after}", re.IGNORECASE)


_OTHER_ROWS = _hyphened_any_of(OTHER_ROWS_WORDS)
_COUNT_PHRASES = _hyphened_any_of(COUNT_PHRASES)
# Channel owns these lists: hyphened words that hold a number word but give
# no count ("one-off"), and units a number may be hyphened to ("a 2-day
# trip"). Only a real hyphen joins them (ASCII, U+2010 or U+2011), never a
# dash or a minus.
HYPHEN_COMPOUNDS = ("one-off", "one-time", "one-way", "one-day", "single-use", "two-way")
HYPHEN_UNITS = (
    "second",
    "minute",
    "hour",
    "day",
    "week",
    "month",
    "year",
    "mile",
    "km",
    "metre",
    "meter",
    "foot",
    "inch",
    "pound",
    "kg",
    "lb",
    "page",
    "step",
    "star",
    "point",
    "person",
    "seat",
    "room",
    "bed",
    "door",
    "piece",
    "pack",
    "litre",
    "liter",
)
_REAL_HYPHENS = "-\u2010\u2011"
_JOINED_WORD = re.compile(r"[^\W\d_]+")
# "Only" opening a sentence ("Only Fix login is open.").
_ONLY_FIRST = re.compile(r"(?:^|[.!?;:]\s+)(only)" + _WORD_AFTER, re.IGNORECASE)
_ASCENDING_BOUND = _hyphened_any_of(ASCENDING_BOUND_WORDS)
_DESCENDING_BOUND = _hyphened_any_of(DESCENDING_BOUND_WORDS)
_EITHER_WAY_BOUND = _hyphened_any_of(EITHER_WAY_BOUND_WORDS)
_RANGE = _hyphened_any_of(RANGE_WORDS)
_SUMMARY = _hyphened_any_of(SUMMARY_WORDS)
_SUMMARY_LOWER = re.compile(
    _WORD_BEFORE + "(?:" + "|".join(map(re.escape, SUMMARY_LOWER_CASE)) + ")" + _WORD_AFTER
)
_NUMBER_AHEAD = r"\.?\s+(?=[-+]?\.?\d|(?:" + "|".join(NUMBER_WORDS) + r")(?![^\W_]))"
_ROUGH = _hyphened_any_of(ROUGH_WORDS, after=_NUMBER_AHEAD)
# "~6.5", "6.5-ish" and a rate written with a slash ("12 kWh/day").
_ROUGH_MARKS = re.compile(
    r"~\s*\d|\d\s*-?\s*ish(?![^\W_])|/\s*(?:day|week|month|year|hour|hr)(?![^\W_])",
    re.IGNORECASE,
)
_EST = re.compile(_WORD_BEFORE + r"[^\W\d_]{3,}est" + _WORD_AFTER, re.IGNORECASE)
_EST_EXCEPTIONS = frozenset(EST_EXCEPTIONS)
_CLAIM_WORD_EXCEPTIONS = _hyphened_any_of(CLAIM_WORD_EXCEPTIONS)
# Two numbers, dates or times joined as a range ("3-6.5", "3 to 6.5",
# "from Mon 2027-01-11 to Wed 2027-01-13"), read on a copy with every date
# and time blanked, so a date's own dashes never join anything.
_DATE_MARK = "\x01"
_TIME_MARK = "\x02"
_NUMBER_MARK = "\x03"
_JOINED = re.compile(
    r"[\x01\x02\x03](?:\s*(?:[%\u00b0]|[^\W\d_]{1,12})){0,2}\s*(?:\([^()]*\)\s*)?"
    r"(?:-|to|through|thru|until|till)\s*(?:[^\W\d_]{3,9},?\s+)?\$?\s*[\x01\x02\x03]",
    re.IGNORECASE,
)
# An hour with am or pm and no minutes ("9am", "9 p.m.").
_HOUR_AM_PM = re.compile(r"(?<![\w:.])(\d{1,2})\s*([ap])\.?\s?m\.?(?![^\W_])", re.IGNORECASE)
_AT_BEFORE = re.compile(_WORD_BEFORE + r"at\s+$", re.IGNORECASE)
# Each relative-time phrase and how a date fits it.
_TIME_CLAIMS: Mapping[str, tuple[str, int]] = MappingProxyType(
    {
        **{word: ("day", offset) for word, offset in RELATIVE_DAYS.items()},
        **{word: ("week", offset) for word, offset in RELATIVE_WEEKS.items()},
        **{word: ("past", 0) for word in PAST_DUE_WORDS},
        **{word: ("vague", 0) for word in VAGUE_TIMES},
    }
)
_RELATIVE_TIME = _any_of(tuple(_TIME_CLAIMS))
_PRONOUN = _any_of(PRONOUNS)
_GENERIC = _any_of(GENERIC_PROJECT_PHRASES, _GENERIC_BEFORE, _GENERIC_AFTER)
_OFFER_GAP = r"(?:\s+[^\W_]+(?:['’][^\W_]+)?){0,3}"
_OFFER_VERB = "(?:" + "|".join(OFFER_VERBS) + ")"
_OFFER_SUBJECT = "(?:" + "|".join(OFFER_SUBJECTS) + ")"
_OFFER = re.compile(
    "|".join(
        (
            _any_of(OFFER_PHRASES).pattern,
            _WORD_BEFORE
            + _OFFER_SUBJECT
            + "(?:"
            + "|".join(
                _phrase(modal) if modal.startswith("'") else r"\s+" + _phrase(modal)
                for modal in OFFER_MODALS
            )
            + ")"
            + _OFFER_GAP
            + r"\s+"
            + _OFFER_VERB
            + _WORD_AFTER,
            _WORD_BEFORE
            + "(?:"
            + "|".join(OFFER_QUESTION_MODALS)
            + r")\s+"
            + _OFFER_SUBJECT
            + _OFFER_GAP
            + r"\s+"
            + _OFFER_VERB
            + _WORD_AFTER,
            _WORD_BEFORE + r"let\s+me" + _OFFER_GAP + r"\s+" + _OFFER_VERB + _WORD_AFTER,
        )
    ),
    re.IGNORECASE,
)
_LEFT_OUT_SAID = re.compile(r"left\s+out", re.IGNORECASE)
# A mark right after "No" that answers the question: "No, there are none". A
# dash counts only set off by whitespace ("No - there"), never as a hyphen.
_ANSWER_MARK = re.compile(r"\s*[,.;:!?]|\s+-(?=\s)")
# A listed time at offset zero, which a zone word may name.
_ZERO_OFFSETS = ("Z", "+00:00", "-00:00")
_LONG_DIGIT_RUN = re.compile(r"\d(?:[\s.()+\-]*\d){6,}")

_WORD_NUMBERS: Mapping[str, int] = MappingProxyType(
    {**NUMBER_WORDS, **COUNT_WORDS, **TIMES_WORDS, **ORDINAL_WORDS}
)
_COUNTING_WORDS: Mapping[str, int] = MappingProxyType({**NUMBER_WORDS, **COUNT_WORDS})
_WEEKDAY_SHORTS = frozenset(WEEKDAYS.values())
_SHORT_WEEKDAY_NUMBERS: Mapping[str, int] = MappingProxyType(
    {short: number for number, short in enumerate(WEEKDAYS.values())}
)

_EMPTY: Mapping[str, Any] = MappingProxyType({})


# --- the public types --------------------------------------------------------------


@dataclass(frozen=True)
class RecordedRead:
    """One of this question's reads, as the read recorder kept it.

    ``id`` is Channel's own ("r1", "r2" and on, contract §7). ``tool`` is
    ``map`` or ``rows``. ``args`` are the model's arguments as sent.
    ``result`` is the tool's ``structuredContent``, or ``None`` for a read
    that ended in a tool error: it keeps its number but can't be cited.
    """

    id: str
    tool: str
    args: Mapping[str, Any]
    result: Mapping[str, Any] | None


@dataclass(frozen=True)
class Fact:
    """One listed fact of a statement. Only the fields its ``kind`` uses are set.

    - ``cell``: ``row`` (a ``ref``), ``column`` (dotted allowed), ``value``
    - ``total``: ``value``
    - ``count``: ``key``, ``value``
    - ``clock``: ``field`` (``now``, ``today`` or ``weekday``), ``value``
    """

    read: str
    kind: str
    value: Any
    row: str | None = None
    column: str | None = None
    key: Any = None
    field: str | None = None


@dataclass(frozen=True)
class Statement:
    """One parsed statement: its text, its declared project (an id or None) and its facts.

    ``exact_reads`` names the reads whose ``complete: false`` does not make
    this statement partial (contract v2 §7, #705). Only a count statement
    sets it, for its read when that read has no ``not_compared`` (§7 (a));
    never the submission. Channel applies §7 (b) to no statement yet: a
    model's text stays partial on any incomplete source.
    """

    text: str
    project: str | None
    facts: tuple[Fact, ...]
    exact_reads: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Reason:
    """Why an answer was refused: a code and 1-based positions (None when not applicable).

    ``characters`` is set only on a ``shape`` reason whose text holds
    characters outside the allowlist: their code points, each once, in the
    order they come, at most MAX_SHOWN_CHARACTERS + 1 of them.
    """

    code: str
    statement: int | None
    fact: int | None
    characters: tuple[int, ...] = ()

    @property
    def message(self) -> str:
        """A fixed sentence in Channel's wording, built from the code and positions only,
        and the code points of a shape reason's odd characters, written U+XXXX."""
        if self.statement is None:
            subject = "The answer"
        elif self.fact is None:
            subject = f"Statement {self.statement}"
        else:
            subject = f"Statement {self.statement}, fact {self.fact}"
        if self.code == "shape" and self.characters:
            return f"{subject} {_odd_characters(self.characters)} {_SHAPE_RULES}"
        return f"{subject} {_SENTENCES.get(self.code, _UNKNOWN_SENTENCE)}"


def _odd_characters(characters: tuple[int, ...]) -> str:
    """The shape sentence's opening for characters outside the allowlist.

    Only code points, never the characters: one could be anything.
    """
    shown = ", ".join(f"U+{code:04X}" for code in characters[:MAX_SHOWN_CHARACTERS])
    more = " and others" if len(characters) > MAX_SHOWN_CHARACTERS else ""
    return (
        "is not in the required shape: it holds a character outside what an answer may "
        f"hold ({shown}{more}). Write it another way, or leave it out."
    )


@dataclass(frozen=True)
class CheckResult:
    """The check's verdict. ``statements`` holds the parsed statements when ``ok``.

    ``passed`` holds the 1-based positions of the statements that drew no
    reason, worked out before the reasons are capped, and is empty when the
    answer as a whole drew one. A refusal's retry names them (positions only),
    and the model may send just those: code never drops a statement itself.

    ``none_claimed`` is true when a statement drew ``none_unsupported``, or
    was refused for its shape with a word of a claim of none in its text,
    worked out before the reasons are capped: the retry may then send only
    count statements (#709), wherever the capped list stops.
    """

    ok: bool
    reasons: tuple[Reason, ...]
    statements: tuple[Statement, ...]
    passed: tuple[int, ...] = ()
    none_claimed: bool = False


# What a statement must be: the end of every shape sentence.
_SHAPE_RULES = (
    "Send 1 to 8 statements. Each needs one line of plain text of at most 400 characters "
    "(letters, digits, ASCII punctuation, curly quotes, dashes, the ellipsis and the "
    "degree sign only), a declared project (an id or null) and 1 to 16 facts. Each fact "
    "names a read like r1 and a kind: cell (row, column, value), total (value), count "
    "(key, value) or clock (field now, today or weekday, and value)."
)
# Each sentence follows "The answer", "Statement N" or "Statement N, fact M".
# None of them may ever interpolate anything but those positions (a shape
# reason's code points aside, see Reason.message).
_SENTENCES: Mapping[str, str] = MappingProxyType(
    {
        "shape": "is not in the required shape. " + _SHAPE_RULES,
        "web_address": "contains a web address or an email address. Remove it.",
        "markup": "contains markup. Write plain text only.",
        "unknown_read": "cites a read this question did not make. Cite only this question's reads.",
        "read_failed": "cites a read that ended in an error, so it can't be a source.",
        "map_not_source": (
            "cites the station map for something other than its clock. The map only shows "
            "where to look; cite a table's rows instead."
        ),
        "fact_mismatch": (
            "does not equal what its read holds there. Copy the value exactly as the read gives it."
        ),
        "unlisted_number": ("has a number, or a word for an amount, that none of its facts lists."),
        "cutoff_form": (
            "repeats a limit the person's question sets, and no fact lists it. The only "
            "wording allowed for it is: <total> <row word> have <column> <comparison> "
            "<limit>, exactly, with nothing after the limit but a full stop, not even a "
            "unit, citing only the total of a read filtered by that limit alone. Write the "
            "comparison in words, never a symbol: one of "
            + ", ".join(CUTOFF_WORDS)
            + ", meaning what the question's comparison means. For a total of 0, start "
            "with No."
        ),
        "unlisted_date": "has a date, a time or a month that none of its facts lists.",
        "unlisted_name": (
            "has a name, or a word with a letter outside plain ASCII, that none of its facts, "
            "and no title of a read it cites, holds."
        ),
        "unlisted_quote": "quotes words that are not part of any text value its facts list.",
        "count_noun": (
            "is a count, but not every place that gives that number (for 0, the words no, "
            "zero and none too) is followed, within two words, by the table's own word for "
            "its rows. A count may only be named for what the table's rows are."
        ),
        "count_in_text": (
            "cites a total or a count, or says a count in words. Only a count statement may "
            'give one: send {"count": {"read": "rN"}}, with "key" for one entry of a count_by '
            "read, and code writes the sentence from that read's own filters. Filter the "
            "read to exactly what the question asks."
        ),
        "count_unsure": (
            "counts no rows from a read that could not compare every row, or that filtered on "
            "a column no row holds anything in, so it can't say there are none. Read again with "
            "a filter every row can be compared on: = or in on the values you mean."
        ),
        "count_unwritable": (
            "can't be written as a sentence: its read's filters are too long or hold text an "
            "answer may not, or its table has no usable word for its rows. Read again with "
            "fewer or plainer filters."
        ),
        "at_least": (
            "is a count from a read that could not compare every row. Put the words at least "
            "right before the number."
        ),
        "none_unsupported": (
            "says that something is not so, is missing, is left out or is all there is (a "
            "word like no, not, never, nothing, without, missing, unknown, only, just, except "
            "or pending, or one ending in n't), or says something of all, every, each or both "
            "rows, or of rows it does not cite. A text statement may not. To say there are "
            "none, send a count statement for a read filtered to exactly what is missing, and "
            "code writes the sentence: the next try may send only count or order statements. "
            "If none answers the question, don't submit an answer."
        ),
        "text_after_none": (
            "is a text statement, but the last try said that something is not so or is "
            "missing, or said something of all the rows or of rows it did not cite, so this "
            "try may send only count or order statements. If none answers the question, "
            "don't submit an answer."
        ),
        "order_unwritable": (
            "is an order statement that can't be written: its read is not sorted, searched "
            "words or counted by a column, or gave no row; or the first row's value in the "
            "first sort column is not a number, a date or a time; or its name column, filters "
            "or row words can't be said. Read again, sorted by the one column the question "
            "orders by, and name the row by a plain column such as its title, name or date."
        ),
        "order_unsure": (
            "is an order statement from a read that could not put every row in order or "
            "compare every row, or whose sort column no row holds anything in, so it can't "
            "say which row is first. Read again so that every row can be ordered and compared."
        ),
        "word_search_none": (
            "rests on a total of 0 after a word search alone. The only wording allowed is: "
            'I found no row that says "<the search words>".'
        ),
        "superlative_unsupported": (
            "says where the rows' values range (a word like between, from and to, or "
            "ranging) without citing a cell in the first row of a read sorted by that column "
            "each way, with every row in order. Give each end as an order statement, or leave "
            "the range out."
        ),
        "order_in_text": (
            "puts rows in an order, or says where their values end (a word like next, "
            "latest, highest, most, coldest, peak, up to or as low as). A text statement may "
            'not, whatever it cites. Send an order statement, {"order": {"read": "rN", '
            '"name": "<column>"}}, for a read sorted by the one column the question orders '
            "by, and code writes the sentence; give that row's other cells in a text "
            "statement without the order word."
        ),
        "summary_unsupported": (
            "describes the rows as a whole: what they mostly, usually or on average are, a "
            "pattern, a trend, a rate or a rough amount. No fact can show that. Give the "
            "rows themselves, a count, or the highest or lowest from a sorted read."
        ),
        "rows_unnamed": (
            "gives numbers, dates or times from several rows of one column without naming "
            "each row. Give each with a name its own row holds (a title or a date from that "
            "row, cited), or give one row per statement."
        ),
        "relative_day": (
            "uses a time relative to today (today, tomorrow, this week, overdue and the like) "
            "that the dates it cites do not all fit by their read's clock, or a vague time "
            "(soon, ago, this month) that no date can show."
        ),
        "weekday_mismatch": (
            "names a weekday that the date beside it does not fall on. Drop the weekday, or "
            "correct it from the date: the calendar decides, whatever a cited value says."
        ),
        "left_out_number": (
            "cites a value where a number was left out. Say that the number was left out, "
            "and do not give one."
        ),
        "incomplete_read": (
            "says something of all, every, each or both rows of a read that did not give every row."
        ),
        "unknown_project": (
            "declares a project that is not one of this app's projects. Declare one of their "
            "ids, or null."
        ),
        "wrong_project": (
            "declares a project that the rows it cites are not about. Declare the project "
            "those rows name, or null."
        ),
        "project_total_unfiltered": (
            "counts, ranks or rules out rows for one project from a read that was not "
            "filtered to that project. Read again with a filter on the project column, or "
            "count by it."
        ),
        "project_mention": (
            "names a project other than the one it declares. Declare the project it names, "
            "or name none."
        ),
        "unresolved_generic": (
            "uses a general word for the project, and which project that is can't be worked "
            "out here. Name the project instead."
        ),
        "offer": "offers to look further. Do the reading now, or answer with what was read.",
    }
)
_UNKNOWN_SENTENCE = "was refused."


# --- the check ---------------------------------------------------------------------


def check_answer(
    submission: Any,
    reads: Sequence[RecordedRead],
    projects: Sequence[Project],
    station_hint: str | None,
    *,
    question: str | None = None,
    text_statements: bool = True,
) -> CheckResult:
    """Accept or refuse a ``submit_answer`` call. Never raises.

    ``reads`` are this question's recorded reads only, ``projects`` the
    swap's projects, ``station_hint`` the request's ``station`` or None, and
    ``question`` the person's question, whose cutoffs a statement may say
    back in one fixed wording (see the module docstring). With
    ``text_statements`` false, every text statement is ``text_after_none``
    and only count statements are checked (#709).
    """
    try:
        return _check(submission, reads, projects, station_hint, question, text_statements)
    except Exception:
        # Fail closed. Nothing reachable is known to raise; this is the
        # backstop for a value no JSON can make (and deep recursion).
        return CheckResult(False, (Reason("shape", None, None),), ())


def _check(
    submission: Any,
    reads: Sequence[RecordedRead],
    projects: Sequence[Project],
    station_hint: str | None,
    question: str | None,
    text_statements: bool,
) -> CheckResult:
    raw = submission.get("statements") if isinstance(submission, Mapping) else None
    if not isinstance(raw, (list, tuple)) or not 1 <= len(raw) <= MAX_STATEMENTS:
        return CheckResult(False, (Reason("shape", None, None),), ())
    by_id: dict[str, RecordedRead] = {}
    for read in reads:
        by_id.setdefault(read.id, read)
    context = _Context(
        reads=by_id,
        projects=tuple(projects),
        station_hint=station_hint if isinstance(station_hint, str) else None,
        cutoffs=_cutoffs(question) if isinstance(question, str) else frozenset(),
    )
    reasons: list[Reason] = []
    statements: list[Statement] = []
    inherited: str | None = None  # the project an earlier statement declared
    misshapen_none = False
    for position, raw_statement in enumerate(raw, start=1):
        if isinstance(raw_statement, Mapping) and "count" in raw_statement:
            statement, found = _count_statement(raw_statement, position, context, inherited)
            reasons.extend(found)
            if statement is None:
                continue
            statements.append(statement)
        elif isinstance(raw_statement, Mapping) and "order" in raw_statement:
            statement, found = _order_statement(raw_statement, position, context, inherited)
            reasons.extend(found)
            if statement is None:
                continue
            statements.append(statement)
        elif not text_statements:
            # The last try was a claim of none (#709): text can't reword it.
            reasons.append(Reason("text_after_none", position, None))
            continue
        else:
            statement, shape = _parse_statement(raw_statement, position)
            if statement is None:
                reasons.extend(shape)
                # Never judged, so read for a claim of none all the same (#709).
                text = raw_statement.get("text") if isinstance(raw_statement, Mapping) else None
                misshapen_none = misshapen_none or (isinstance(text, str) and _says_none(text))
                continue
            statements.append(statement)
            reasons.extend(_StatementCheck(statement, position, context, inherited).run())
        if statement.project is not None:
            inherited = statement.project
    # Before the cap, so a statement whose reasons were all cut never counts as passed.
    refused = {reason.statement for reason in reasons}
    passed = (
        ()
        if None in refused
        else tuple(position for position in range(1, len(raw) + 1) if position not in refused)
    )
    none_claimed = misshapen_none or any(r.code == "none_unsupported" for r in reasons)
    kept = list(dict.fromkeys(reasons))[:MAX_REASONS]  # dedupe, keeping first-seen order
    if kept:
        return CheckResult(False, tuple(kept), (), passed, none_claimed)
    return CheckResult(True, (), tuple(statements), passed)


_TimeValue = tuple[int, int, int | None]  # hour, minute, second


@dataclass(frozen=True)
class _Listing:
    """What a statement's listed text values list, worked out once per check."""

    dashed: str  # the values with every dash as "-"
    folded: str  # NFKC, dashes, case-folded and with its spaces normalised
    numbers: frozenset[Decimal]
    times: frozenset[_TimeValue]
    words: frozenset[str]  # whole words, NFKC and case-folded
    weekdays: frozenset[str]  # the short weekdays its dates carry (§4.2), where right
    dates: frozenset[date]  # every calendar date it holds, timestamps' included
    zero_offset: bool  # it holds a time at offset zero (Z, +00:00 or -00:00)


# A cutoff as a question says it: the ``where`` op its words mean, its
# number, and its unit (the word right after the number, or a degree sign's
# letter as "°c" or "°f"), if any.
_Cutoff = tuple[str, Decimal, str | None]


@dataclass(frozen=True)
class _Context:
    reads: Mapping[str, RecordedRead]
    projects: tuple[Project, ...]
    station_hint: str | None
    # The cutoffs the person's question sets (see _cutoffs).
    cutoffs: frozenset[_Cutoff] = frozenset()
    listings: dict[str, _Listing] = dataclasses.field(default_factory=dict)
    columns: dict[str, frozenset[str]] = dataclasses.field(default_factory=dict)

    def listing(self, text: str) -> _Listing:
        """``text`` read once per check, however many facts list it."""
        found = self.listings.get(text)
        if found is None:
            found = self.listings[text] = _listing(text)
        return found

    def columns_of(
        self, read: str, args: Mapping[str, Any], result: Mapping[str, Any]
    ) -> frozenset[str]:
        """A cited ``rows`` read's column words (:func:`_columns`), once per check."""
        found = self.columns.get(read)
        if found is None:
            found = self.columns[read] = _columns(args, result)
        return found


# --- shape -------------------------------------------------------------------------


def _parse_statement(raw: Any, position: int) -> tuple[Statement | None, list[Reason]]:
    if not isinstance(raw, Mapping):
        return None, [Reason("shape", position, None)]
    # Untrusted until checked just below.
    text: Any = raw.get("text")
    facts: Any = raw.get("facts")
    project: Any = raw.get("project", 0)  # 0: absent, which is not a string or null
    shape: list[Reason] = []
    odd = _outside_allowlist(text) if isinstance(text, str) else ()
    text_ok = (
        isinstance(text, str) and len(text) <= MAX_TEXT_CHARS and text.strip() != "" and not odd
    )
    facts_ok = isinstance(facts, (list, tuple)) and 1 <= len(facts) <= MAX_FACTS
    if not (text_ok and (project is None or isinstance(project, str)) and facts_ok):
        shape.append(Reason("shape", position, None, odd))
    parsed: list[Fact] = []
    if facts_ok:
        for index, raw_fact in enumerate(facts, start=1):
            fact = _parse_fact(raw_fact)
            if fact is None:
                shape.append(Reason("shape", position, index))
            else:
                parsed.append(fact)
    if shape:
        return None, shape
    return Statement(text=text, project=project, facts=tuple(parsed)), []


def _outside_allowlist(text: str) -> tuple[int, ...]:
    """The code points in ``text`` that are off the allowlist (see the module
    docstring): each once, in the order they come, and at most
    MAX_SHOWN_CHARACTERS + 1, where the scan stops.

    Control, format, surrogate, private-use and unassigned characters are
    none of the allowed kinds, so they are found too.
    """
    found: list[int] = []
    in_word = False
    for ch in text:
        code = ord(ch)
        if any(low <= code <= high for low, high in DEFAULT_IGNORABLE):
            allowed = False
        elif 0x20 <= code <= 0x7E:
            allowed = True
            in_word = ch.isalnum()
        elif ch in TYPOGRAPHIC_MARKS:
            allowed = True
            in_word = False
        else:
            category = unicodedata.category(ch)
            allowed = category[0] == "L" or category == "Nd"
            # A mark is allowed only inside a word.
            allowed = allowed or (category in ("Mn", "Mc") and in_word)
            in_word = allowed
        if not allowed:
            in_word = False
            if code not in found:
                found.append(code)
                if len(found) > MAX_SHOWN_CHARACTERS:
                    break
    return tuple(found)


def _parse_fact(raw: Any) -> Fact | None:
    if not isinstance(raw, Mapping):
        return None
    read, kind = raw.get("read"), raw.get("kind")
    if not (isinstance(read, str) and _READ_ID.fullmatch(read)):
        return None
    if not (isinstance(kind, str) and kind in KINDS) or "value" not in raw:
        return None
    value = raw["value"]
    if kind == "cell":
        row, column = raw.get("row"), raw.get("column")
        if not (isinstance(row, str) and row and isinstance(column, str) and column):
            return None
        return Fact(read, kind, value, row=row, column=column)
    if kind == "clock":
        field = raw.get("field")
        if not (isinstance(field, str) and field in CLOCK_FIELDS and isinstance(value, str)):
            return None
        return Fact(read, kind, value, field=field)
    if _num(value) is None:
        return None
    if kind == "total":
        return Fact(read, kind, value)
    key = raw.get("key", [])  # []: absent, which is not a key
    if not (key is None or isinstance(key, (str, bool)) or _num(key) is not None):
        return None
    return Fact(read, kind, value, key=key)


# --- values ------------------------------------------------------------------------


def _num(value: Any) -> Decimal | None:
    """A finite number as a Decimal, so 6.50 equals 6.5 and 2 equals 2.0. Never a bool."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    try:
        number = Decimal(str(value))
    except ValueError:  # an int past Python's 4300-digit str() limit
        return None
    return number if number.is_finite() else None


def _dated_or_numeric(value: Any) -> bool:
    """A number, or a text holding a digit (a date, a time or an amount)."""
    if _num(value) is not None:
        return True
    return any(_ASCII_DIGIT.search(text) for text in _strings(value))


def _is_blank(value: Any) -> bool:
    """Nothing there (§4.2): null, or a string of nothing but whitespace."""
    return value is None or (isinstance(value, str) and value.strip() == "")


def _equal(a: Any, b: Any) -> bool:
    """A listed value ``a`` against a stored value ``b``, type-aware.

    Numbers compare by value (6.50 is 6.5, 2 is 2.0) and a bool is never a
    number. A null ``a`` matches a blank ``b``; a string matches only the
    same string.
    """
    if isinstance(a, str) and isinstance(b, str):
        return a == b  # the common case, first: no number is a string
    na, nb = _num(a), _num(b)
    if na is not None or nb is not None:
        return na == nb
    if a is None:
        return _is_blank(b)
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, str) or isinstance(b, str):
        return isinstance(a, str) and isinstance(b, str) and a == b
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    return False


def _same_key(a: Any, b: Any) -> bool:
    """A ``counts`` value and a fact's key: as :func:`_equal`, but null is only null."""
    if a is None or b is None:
        return a is None and b is None
    return _equal(a, b)


def _leaves(value: Any) -> Iterator[Any]:
    """Every scalar in ``value``, through lists and objects, at most MAX_WALK_NODES."""
    stack = [value]
    visited = 0
    while stack and visited < MAX_WALK_NODES:
        visited += 1
        item = stack.pop()
        if item is None or isinstance(item, (str, int, float)):
            yield item  # a JSON scalar, checked first: the Mapping check is slow
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, Mapping):
            stack.extend(item.values())
        else:
            yield item


def _strings(value: Any) -> list[str]:
    return [leaf for leaf in _leaves(value) if isinstance(leaf, str)]


def _fan_out(nodes: list[Any]) -> Iterator[Any]:
    """``nodes`` with every list on the way opened into its elements."""
    stack = list(nodes)
    visited = 0
    while stack and visited < MAX_WALK_NODES:
        visited += 1
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
        else:
            yield node


def _reach(row: Mapping[str, Any], column: str) -> tuple[list[Any], bool]:
    """A dotted column's values in ``row``, and whether any path found nothing there."""
    nodes: list[Any] = [row]
    absent = False
    for part in column.split("."):
        found: list[Any] = []
        for node in _fan_out(nodes):
            if isinstance(node, Mapping) and part in node:
                found.append(node[part])
            else:
                absent = True
        nodes = found
    return nodes, absent


def _in_list(value: Any, stored: Any) -> bool:
    """``value`` equals one element of a list cell."""
    return isinstance(stored, (list, tuple)) and any(_equal(value, item) for item in stored)


def _cell_matches(
    fact: Fact, row: Mapping[str, Any], args: Mapping[str, Any], result: Mapping[str, Any]
) -> bool:
    """A cell fact against its cell: the whole cell, or one element of a list cell.

    A null fact matches a null that is there. It matches a blank or absent
    cell only when the column is known for that read, so a model can't cite
    a made-up column as "nothing there".
    """
    column = fact.column or ""
    cells, absent = _reach(row, column)
    if fact.value is not None:
        return any(_equal(fact.value, stored) or _in_list(fact.value, stored) for stored in cells)
    if any(stored is None or _in_list(None, stored) for stored in cells):
        return True
    blank = absent or any(isinstance(stored, str) and _is_blank(stored) for stored in cells)
    return blank and _column_known(column, row, args, result)


def _column_known(
    column: str, row: Mapping[str, Any], args: Mapping[str, Any], result: Mapping[str, Any]
) -> bool:
    """The read shows ``column`` exists: asked for, named by the table, or in another row.

    The cited row itself never counts: a blank there is what needs earning.
    """
    asked = args.get("columns")
    about = result.get("about")
    names = [
        *(asked if isinstance(asked, (list, tuple)) else ()),
        about.get("column") if isinstance(about, Mapping) else None,
        result.get("as_of_column"),
        *_as_list(result.get("blank_columns")),
        *_as_list(result.get("empty_columns")),
    ]
    if any(isinstance(name, str) and name == column for name in names):
        return True
    rows = result.get("rows")
    return isinstance(rows, (list, tuple)) and any(
        other is not row and isinstance(other, Mapping) and len(_reach(other, column)[0]) > 0
        for other in rows
    )


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _truthy(value: Any) -> bool:
    """A partner flag like ``not_compared``: present only when it applies (§4.2)."""
    return value is not None and value is not False and value != 0 and value != [] and value != ""


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _known_project(value: Any) -> bool:
    """A project id in a table: blank or ``untagged`` means nobody knows (§5.2)."""
    return isinstance(value, str) and value.strip() not in ("", "untagged")


def _dashes(text: str) -> str:
    """``text`` with every dash (Unicode Pd, and U+2212 minus) as "-". Same length.

    Only non-ASCII characters are looked at: the one ASCII dash is "-".
    """
    return _NON_ASCII.sub(_as_dash, text)


def _as_dash(match: re.Match[str]) -> str:
    ch = match.group()
    return "-" if ch == "\u2212" or unicodedata.category(ch) == "Pd" else ch


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


# --- tokens ------------------------------------------------------------------------


@dataclass(frozen=True)
class _Token:
    kind: str  # date | time | compound | number | word
    text: str
    start: int

    @property
    def end(self) -> int:
        return self.start + len(self.text)


def _tokens(text: str) -> list[_Token]:
    return [_Token(m.lastgroup or "word", m.group(), m.start()) for m in _TOKEN.finditer(text)]


def _words(phrase: str) -> tuple[str, ...]:
    return tuple(word.casefold() for word in _WORD_RE.findall(phrase))


def _noun_after(tokens: list[_Token], index: int, noun: tuple[str, ...]) -> bool:
    """``noun`` starts within the next two words after ``tokens[index]``."""
    for offset in (1, 2):
        window = tokens[index + offset : index + offset + len(noun)]
        if tuple(token.text.casefold() for token in window) == noun:
            return True
    return False


def _none_of(tokens: list[_Token], index: int, noun: tuple[str, ...]) -> bool:
    """``tokens[index]`` is "none", then "of", a word of NONE_OF_DETERMINERS and
    ``noun`` ("none of the orders")."""
    words = tuple(token.text.casefold() for token in tokens[index : index + 3 + len(noun)])
    return (
        words[:2] == ("none", "of")
        and words[2:3] in [(d,) for d in NONE_OF_DETERMINERS]
        and words[3:] == noun
    )


def _after_determiner(tokens: list[_Token], index: int) -> bool:
    """A word of ONE_DETERMINERS sits right before ``tokens[index]``."""
    return index > 0 and tokens[index - 1].text.casefold() in ONE_DETERMINERS


def _token_number(tokens: list[_Token], index: int) -> Decimal | None:
    """The number a token writes, or None: digits, a number word, "one" or an ordinal."""
    token = tokens[index]
    if token.kind == "number":
        return _digits(token.text)
    if token.kind == "compound":
        tens, unit = token.text.casefold().split("-")
        return Decimal(_TENS[tens] + _UNITS[unit])
    if token.kind != "word":
        return None
    word = token.text.casefold()
    if word in _WORD_NUMBERS:
        return Decimal(_WORD_NUMBERS[word])
    if word == ONE_WORD and not _after_determiner(tokens, index):
        return Decimal(1)
    return None


def _digits(text: str) -> Decimal:
    """A number token's value: thousands commas and a ``%`` sign dropped."""
    return Decimal(text.rstrip("%").replace(",", ""))


def _renders(tokens: list[_Token], index: int, number: Decimal) -> bool:
    """Whether ``tokens[index]`` writes the count ``number`` (ordinals and "twice" don't)."""
    token = tokens[index]
    if token.kind in ("number", "compound"):
        return _token_number(tokens, index) == number
    if token.kind != "word":
        return False
    word = token.text.casefold()
    if word in _COUNTING_WORDS:
        return _COUNTING_WORDS[word] == number
    if word == ONE_WORD:
        return number == 1 and not _after_determiner(tokens, index)
    return number == 0 and word in ZERO_WORDS


def _is_number_like(token: _Token) -> bool:
    """A token a magnitude word can scale: digits, or a word for a count."""
    word = token.text.casefold()
    return token.kind in ("number", "compound") or word in _COUNTING_WORDS or word == ONE_WORD


def _spaced(text: str, first: _Token, second: _Token) -> bool:
    """Only spaces stand between ``first`` and ``second`` in ``text``."""
    gap = text[first.end : second.start]
    return gap != "" and gap.isspace()


_DEGREE_UNIT = re.compile(r" ?\u00b0 ?([CF])(?![^\W_])")
_QUESTION_END = re.compile(r"\s*(?:[?.!]|$)")
_CONTRACTION = re.compile(r"n['\u2019\u02bc]t$")


def _cutoff_at(text: str, tokens: list[_Token], index: int) -> _Cutoff | None:
    """The cutoff ``tokens[index]`` says, or None.

    The token is a number in digits (never with ``%``), a hyphenated tens
    word or a word of NUMBER_WORDS, and the words of CUTOFF_WORDS sit right
    before it, with only spaces between. Its unit is a degree sign with C or
    F right after the number, or else the word right after it, set apart by
    spaces alone; with nothing after it but the end of the sentence it has
    none. Anything else after it, or a unit of _NO_UNIT_WORDS ("degrees"),
    and it is no cutoff Channel can read.
    """
    token = tokens[index]
    if token.kind in ("number", "compound") and not token.text.endswith("%"):
        number = _token_number(tokens, index)
    elif token.kind == "word" and token.text.casefold() in NUMBER_WORDS:
        number = Decimal(NUMBER_WORDS[token.text.casefold()])
    else:
        return None
    for size in (2, 1):
        start = index - size
        words = tokens[max(start, 0) : index]
        if start < 0 or any(word.kind != "word" for word in words):
            continue
        pairs = zip(words, tokens[start + 1 : index + 1], strict=True)
        if not all(_spaced(text, a, b) for a, b in pairs):
            continue
        op = CUTOFF_WORDS.get(" ".join(word.text.casefold() for word in words))
        if op is None:
            continue
        after = tokens[index + 1] if index + 1 < len(tokens) else None
        degree = _DEGREE_UNIT.match(text, token.end)
        unit: str | None = None
        if degree is not None:
            unit = "\u00b0" + degree.group(1).casefold()
        elif after is not None and after.kind == "word" and _spaced(text, token, after):
            unit = after.text.casefold()
            if unit in _NO_UNIT_WORDS:
                return None
        elif not _QUESTION_END.match(text, token.end):
            return None
        return op, cast(Decimal, number), unit
    return None


def _cutoffs(question: str) -> frozenset[_Cutoff]:
    """Every cutoff the person's question sets (:func:`_cutoff_at`), or none at
    all when it holds a word of CUTOFF_TURNS or one ending in "n't": "no more
    than 20" and "didn't go over 20" ask about another limit than they say."""
    text = _dashes(_nfkc(question))
    tokens = _tokens(text)
    for token in tokens:
        word = token.text.casefold()
        if word in CUTOFF_TURNS or _CONTRACTION.search(word):
            return frozenset()
    found = (_cutoff_at(text, tokens, index) for index in range(len(tokens)))
    return frozenset(cutoff for cutoff in found if cutoff is not None)


def _alternatives(options: Iterable[str]) -> str:
    return "(?:" + "|".join(re.escape(option) for option in options) + ")"


def _cutoff_form(
    text: str, result: Mapping[str, Any], field: str, op: str, count: int
) -> re.Match[str] | None:
    """``text``, its spaces collapsed, as the one wording a cutoff may be said
    back in: "[At least] <total> <row word> has|have <column> <comparison>
    <limit>[.]", case ignored.

    The total is the count in digits (thousands commas allowed), or "No" or
    "0" for 0; the row word is the table's, one or many; the column is its
    name as written, or with "_", "-" and "." as spaces; the comparison is
    any of CUTOFF_WORDS for ``op``; and the limit is digits with no leading
    zero and no comma.
    """
    nouns = [words for words in (_row_noun(result, False), _row_noun(result, True)) if words]
    if not nouns:
        return None
    totals = ["no", "0"] if count == 0 else [str(count), f"{count:,}"]
    columns = {field, re.sub(r"[_.\-]", " ", field)}
    comparisons = [phrase for phrase, means in CUTOFF_WORDS.items() if means == op]
    pattern = (
        r"(?:at least )?"
        + _alternatives(totals)
        + " "
        + _alternatives(" ".join(words) for words in nouns)
        + " (?:has|have) "
        + _alternatives(columns)
        + " "
        + _alternatives(comparisons)
        + r" (?P<limit>(?:0|[1-9][0-9]*)(?:\.[0-9]+)?)\.?"
    )
    return re.fullmatch(pattern, " ".join(text.split()), re.IGNORECASE)


def _blank_out(match: re.Match[str]) -> str:
    return " " * len(match.group())


def _odd_numeral(text: str) -> bool:
    """``text`` holds a character with a numeric value that isn't an ASCII digit."""
    return any(not "0" <= ch <= "9" and unicodedata.numeric(ch, None) is not None for ch in text)


def _has_non_ascii_letter(word: str) -> bool:
    """A character past ASCII in ``word``; curly apostrophes don't count."""
    return any(ord(ch) > 0x7E and ch not in "\u2018\u2019" for ch in word)


def _time_value(token: _Token, source: str) -> tuple[_TimeValue | None, int]:
    """A time token as 24-hour (hour, minute, second), and where an am/pm after it ends.

    An hour outside 1 to 12 before am or pm is no time at all (None).
    """
    parts = [int(part) for part in token.text.split(":")]
    second = parts[2] if len(parts) > 2 else None
    suffix = _AM_PM.match(source, token.end)
    if suffix is None:
        return (parts[0], parts[1], second), token.end
    if not 1 <= parts[0] <= 12:
        return None, suffix.end()
    hour = parts[0] % 12 + (12 if suffix.group(1).lower() == "p" else 0)
    return (hour, parts[1], second), suffix.end()


def _listing(text: str) -> _Listing:
    """What a listed text value lists: its numbers, times, words and dated weekdays.

    It is read with every dash as "-", so a value written "−5" lists -5. A
    weekday written before a date is listed only when the calendar agrees:
    a value can't vouch for a weekday its own date contradicts.
    """
    dashed = _dashes(text)
    tokens = _tokens(dashed)
    numbers: set[Decimal] = set()
    times: set[_TimeValue] = set()
    zero_offset = False
    for index, token in enumerate(tokens):
        number = _token_number(tokens, index)
        if number is not None:
            numbers.add(number)
        # A time comes from a datetime's clock part or a time of its own; an
        # offset like -05:00 is never one.
        clock = _CLOCK_IN_DATE.search(token.text) if token.kind == "date" else None
        if clock is not None:
            hour, minute, second = clock.groups()
            times.add((int(hour), int(minute), int(second) if second else None))
            zero_offset = zero_offset or token.text.endswith(_ZERO_OFFSETS)
        elif token.kind == "time":
            time, _ = _time_value(token, dashed)
            if time is not None:
                times.add(time)
    folded = _nfkc(dashed).casefold()
    words: set[str] = set()
    for word in _WORD_RE.findall(folded):
        words.add(word)
        if "'" in word or "\u2019" in word:
            words.update(_APOSTROPHE.split(word))  # "gamma's" also lists "gamma"
    return _Listing(
        dashed=dashed,
        folded=" ".join(folded.split()),
        numbers=frozenset(numbers),
        times=frozenset(times),
        words=frozenset(words),
        weekdays=frozenset(
            match.group(1)
            for match in _DATED_WEEKDAY.finditer(folded)
            if _falls_on(_parse_date(match.group(2)), _SHORT_WEEKDAY_NUMBERS[match.group(1)])
        ),
        dates=frozenset(
            day
            for match in _ISO_DATE.finditer(dashed)
            if (day := _parse_date(match.group())) is not None
        ),
        zero_offset=zero_offset,
    )


def _falls_on(day: date | None, weekday: int) -> bool:
    return day is not None and day.weekday() == weekday


@dataclass(frozen=True)
class _WrittenDate:
    """A date written out, as :data:`_WRITTEN_DATE` read it."""

    month: int  # 0 when no month word folds to the one written
    day: int
    year: int | None
    # Its form is one a listed date has: no leading zero, and the day's own
    # ordinal if it has one ("2nd", never "2th").
    well_formed: bool

    def names(self, listed: frozenset[date]) -> list[date]:
        """The listed dates it names: its month and day, and its year when it has one."""
        return [
            day
            for day in sorted(listed)
            if (day.month, day.day) == (self.month, self.day) and self.year in (None, day.year)
        ]


def _written(match: re.Match[str]) -> _WrittenDate:
    month, day, ordinal, year = match.group("m1", "d1", "o1", "y1")
    if month is None:
        month, day, ordinal, year = match.group("m2", "d2", "o2", "y2")
    number = int(day)
    return _WrittenDate(
        month=MONTH_NUMBERS.get(month.casefold(), 0),
        day=number,
        year=None if year is None else int(year),
        well_formed=not day.startswith("0")
        and (ordinal is None or ordinal.casefold() == _ordinal(number)),
    )


def _ordinal(number: int) -> str:
    """The ordinal suffix of a day: 1st, 2nd, 3rd, 4th, 11th to 13th, 21st, 22nd, 31st."""
    if number in (11, 12, 13):
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")


def _full_date(match: re.Match[str], listed: frozenset[date]) -> date | None:
    """The calendar date a :data:`_FULL_DATE` match writes, or None if there is none.

    A written date with a year is that day on the calendar. One with no year
    is the listed date it names, when it names exactly one: anything else
    would be a guess.
    """
    if match.group("iso"):
        return _parse_date(match.group("iso"))
    written = _written(match)
    if written.year is None:
        named = written.names(listed)
        return named[0] if len(named) == 1 else None
    try:
        return date(written.year, written.month, written.day)
    except ValueError:  # February 30, or a case form no month word folds to
        return None


def _weekday_pairs(text: str, listed: frozenset[date] = frozenset()) -> dict[int, bool]:
    """Each weekday written right beside a full date: where it starts, and
    whether the calendar agrees. ``listed`` are the listed dates a written
    date with no year may name.

    A weekday before its own date is that date's, never also the one before
    it: in "Mon 2027-01-04 (Tue 2027-01-05)" the Tue is 2027-01-05's.
    """
    pairs: dict[int, bool] = {}
    for pattern in (_WEEKDAY_THEN_DATE, _DATE_THEN_WEEKDAY):
        for match in pattern.finditer(text):
            start = match.start("wd")
            day = _full_date(match, listed)
            if day is None or start in pairs:
                continue
            pairs[start] = _falls_on(day, WEEKDAY_NUMBERS.get(match.group("wd").casefold(), -1))
    return pairs


def _parse_date(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _clock_today(result: Mapping[str, Any] | None) -> date | None:
    today = result.get("today") if result is not None else None
    match = _ISO_DATE.match(today) if isinstance(today, str) else None
    return _parse_date(match.group()) if match else None


def _fits(kind: str, offset: int, today: date | None, day: date) -> bool:
    """``day`` fits a relative-time claim by the clock's ``today``."""
    if today is None:
        return False
    if kind == "day":
        return (day - today).days == offset
    if kind == "week":  # the Monday of each date's ISO week, as an ordinal: no overflow
        return day.toordinal() - day.weekday() == today.toordinal() - today.weekday() + offset
    return day < today  # past due


# --- what a cited read's columns and filters list ----------------------------------


def _columns(args: Mapping[str, Any], result: Mapping[str, Any]) -> frozenset[str]:
    """The words a cited ``rows`` read's column names list, for the name rule only."""
    words: set[str] = set()
    for name in set(_column_names(args, result)):
        words.update(_column_words(name))
    return frozenset(words)


def _column_names(args: Mapping[str, Any], result: Mapping[str, Any]) -> list[str]:
    """The read's column names, each borne out by its answer.

    Its answer's own: the keys of the rows it gave, the ``columns`` it names
    and its ``as_of_column``. A column its arguments name (asked for,
    filtered, sorted or counted by) only when a returned row holds it or
    the answer names it. When it gave no rows, a column it filtered, sorted
    or counted by also counts when it searched rows and does not call that
    column empty or blank: §4.2 has it name in ``empty_columns`` every such
    column that no row holds anything in, and a column it does not have
    holds nothing in any row.
    """
    rows = _as_list(result.get("rows"))
    mappings = [row for row in rows if isinstance(row, Mapping)]
    own = set(_texts_in(result.get("columns")))
    as_of = result.get("as_of_column")
    if isinstance(as_of, str):
        own.add(as_of)
    names = [key for row in mappings for key in row if isinstance(key, str) and key != "ref"]
    names.extend(own)
    fields = [
        *_texts_in(
            [item.get("field") for item in _as_list(args.get("where")) if isinstance(item, Mapping)]
        ),
        *(key.removeprefix("-") for key in _texts_in(args.get("sort"))),
        *_texts_in([args.get("count_by")]),
    ]
    held = _paths(mappings)
    asked = dict.fromkeys([*_texts_in(args.get("columns")), *fields])
    names.extend(name for name in asked if name in own or name in held)
    searched = _num(result.get("searched"))
    if not rows and searched is not None and searched > 0:
        nothing = {*_texts_in(result.get("blank_columns")), *_texts_in(result.get("empty_columns"))}
        names.extend(name for name in fields if name not in nothing)
    return names


def _paths(rows: list[Mapping[str, Any]]) -> set[str]:
    """Every column the rows hold, dotted when nested ("data", "data.name"),
    through lists too, as :func:`_reach` reads them. At most MAX_WALK_NODES."""
    found: set[str] = set()
    stack: list[tuple[str, Any]] = [("", row) for row in rows]
    visited = 0
    while stack and visited < MAX_WALK_NODES:
        visited += 1
        prefix, node = stack.pop()
        if isinstance(node, Mapping):
            for key, value in node.items():
                if isinstance(key, str):
                    path = f"{prefix}.{key}" if prefix else key
                    found.add(path)
                    stack.append((path, value))
        elif isinstance(node, (list, tuple)):
            stack.extend((prefix, item) for item in node)
    return found


def _texts_in(value: Any) -> list[str]:
    return [item for item in _as_list(value) if isinstance(item, str)]


def _column_words(name: str) -> set[str]:
    """The words a column name lists, case-folded: its parts between "_", "-", "."
    and spaces, each part's camel-case pieces, and each two neighbouring pieces
    as one ("PowerKWh" lists "powerkwh", "power", "k", "wh" and "kwh")."""
    text = _dashes(_nfkc(name))
    words = set(_WORD_RE.findall(text.casefold()))
    for part in _WORD_RE.findall(text):
        pieces = _WORD_RE.findall(_camel_parts(part).casefold())
        words.update(pieces)
        words.update(first + second for first, second in zip(pieces, pieces[1:], strict=False))
    return words


def _camel_parts(word: str) -> str:
    """``word`` with a space at each camel-case boundary: "powerKwh" is "power Kwh",
    "kWh" is "k Wh" and "HTTPCalls" is "HTTP Calls". One pass: linear."""
    out: list[str] = []
    for index, ch in enumerate(word):
        if index and ch.isupper():
            after = word[index + 1 : index + 2]
            if not word[index - 1].isupper() or after.islower():
                out.append(" ")
        out.append(ch)
    return "".join(out)


# --- projects ----------------------------------------------------------------------


def _project_word(word: str) -> re.Pattern[str] | None:
    """A project id or name, with any run of space, "-", "_" or "." between its parts.

    "project-a" matches "project-a", "project_a", "project a" and "projecta".
    """
    parts = [part for part in _PROJECT_SEPARATORS.split(_dashes(word)) if part]
    if not any(_WORD_RE.search(part) for part in parts):
        return None  # nothing to match as a word
    body = r"[\s\-_.]*".join(re.escape(part).replace("'", "['’]") for part in parts)
    return re.compile(_WORD_BEFORE + body + _WORD_AFTER, re.IGNORECASE)


_Hit = tuple[int, int, str | None]  # start, end, project id (None: a general phrase)


def _project_hits(text: str, projects: Sequence[Project]) -> list[_Hit]:
    hits: list[_Hit] = []
    for project in projects:
        for word in (project.id, *project.names):
            pattern = _project_word(word)
            for match in pattern.finditer(text) if pattern else ():
                hits.append((match.start(), match.end(), project.id))
    return hits


def _resolve(hits: list[_Hit]) -> list[_Hit]:
    """The project words that survive in a text: the longest match wins an overlap.

    So "project-a-2" (an id) beats "project-a", and "the Project Alpha" is a
    name, not "the project". Hits with exactly the same span are all kept:
    two projects with one name are both named.
    """
    kept: list[_Hit] = []
    for start, end, owner in sorted(hits, key=_longest_first):
        if all((start, end) == (s, e) or end <= s or start >= e for s, e, _ in kept):
            kept.append((start, end, owner))
    return kept


def _longest_first(hit: _Hit) -> tuple[int, int]:
    start, end, _ = hit
    return -(end - start), start


# --- one cited fact ----------------------------------------------------------------


@dataclass(frozen=True)
class _Cite:
    """A fact with what Channel read behind it."""

    position: int
    fact: Fact
    problem: str | None  # unknown_read | read_failed | map_not_source | fact_mismatch
    tool: str | None  # the read's tool, when its result is usable
    args: Mapping[str, Any]
    result: Mapping[str, Any] | None  # the read's result, when it is an object
    row: Mapping[str, Any] | None  # for a cell: the row with that ref, if any

    @property
    def rows_result(self) -> Mapping[str, Any] | None:
        return self.result if self.tool == "rows" else None

    def stored_strings(self) -> list[str]:
        """The cited cell's text, as the read stores it."""
        if self.row is None or self.fact.column is None:
            return []
        values, _ = _reach(self.row, self.fact.column)
        return [text for value in values for text in _strings(value)]


def _cite(fact: Fact, position: int, context: _Context) -> _Cite:
    read = context.reads.get(fact.read)
    if read is None:
        return _Cite(position, fact, "unknown_read", None, _EMPTY, None, None)
    if read.result is None:
        return _Cite(position, fact, "read_failed", None, _EMPTY, None, None)
    args = read.args if isinstance(read.args, Mapping) else _EMPTY
    result = read.result if isinstance(read.result, Mapping) else None
    tool = read.tool if result is not None else None
    row = _find_row(result, fact.row) if result is not None and fact.row is not None else None
    if read.tool == "map" and fact.kind != "clock":
        problem: str | None = "map_not_source"
    elif result is None or not _matches(fact, result, row, args):
        problem = "fact_mismatch"
    else:
        problem = None
    return _Cite(position, fact, problem, tool, args, result, row)


def _find_row(result: Mapping[str, Any], ref: str) -> Mapping[str, Any] | None:
    rows = result.get("rows")
    if not isinstance(rows, (list, tuple)):
        return None
    for row in rows:
        if isinstance(row, Mapping) and row.get("ref") == ref:
            return row
    return None


def _matches(
    fact: Fact, result: Mapping[str, Any], row: Mapping[str, Any] | None, args: Mapping[str, Any]
) -> bool:
    if fact.kind == "cell":
        return row is not None and _cell_matches(fact, row, args, result)
    if fact.kind == "total":
        stored = _num(result.get("total"))
        return stored is not None and stored == _num(fact.value)
    if fact.kind == "count":
        entry = _count_entry(result, fact.key)
        stored = _num(entry.get("rows")) if entry is not None else None
        return stored is not None and stored == _num(fact.value)
    stored = result.get(fact.field or "")
    return isinstance(stored, str) and stored == fact.value


_ABSENT = object()  # a ``counts`` entry with no ``value``, which no key equals


def _count_entry(result: Mapping[str, Any], key: Any) -> Mapping[str, Any] | None:
    counts = result.get("counts")
    if not isinstance(counts, (list, tuple)):
        return None
    for entry in counts:
        if isinstance(entry, Mapping) and _same_key(entry.get("value", _ABSENT), key):
            return entry
    return None


# --- count statements (#694) ---------------------------------------------------------

_NO_KEY: Any = object()  # a count statement with no ``key``: the read's total
_COUNT_STATEMENT_FIELDS = frozenset({"count", "project", "text", "facts"})
_COUNT_FIELDS = frozenset({"read", "key"})
_ORDER_STATEMENT_FIELDS = frozenset({"order", "project", "text", "facts"})
_ORDER_FIELDS = frozenset({"read", "name"})
# A §4.2 date or time, whole: an optional short weekday, the date, and an
# optional clock and offset. Nothing else, so no claim can ride in it.
_ORDER_DATE = re.compile(
    r"(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) )?[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?:T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?"
)
# Channel owns this list: the order words an order statement says, by the
# kind of value and whether the read is sorted largest or latest first.
ORDER_WORDS = {
    ("number", True): "highest",
    ("number", False): "lowest",
    ("date", True): "latest",
    ("date", False): "earliest",
}
_NUMBER_OPS = {"<": "less than", "<=": "at most", ">": "more than", ">=": "at least"}
# What the model or the partner chose goes into a code-written sentence only
# as a quoted value or a plain name, never as a sentence of its own: no quote
# mark, no sentence break (., !, ?, ; or : before a space or the end), and a
# length cap. Anything else makes the count unwritable.
MAX_FILTER_VALUE_CHARS = 80
MAX_NAME_CHARS = 40
_BREAKS_OUT = re.compile("[\"\u201c\u201d\u02b9-\u02bf\u02ee]|''|[.!?;:](?:\\s|$)")
# Channel owns these lists: abbreviations whose full stop ends no sentence in a
# quoted value, read in their own case. A title's, only before a name that is
# no claim word ("Dr. Sample", not "Dr. All"); a suffix's, only at the end of
# the value ("Elm St.", not "Elm St. All reviews are closed").
VALUE_TITLES = ("Mr", "Mrs", "Ms", "Dr", "Prof", "St", "Mt")
VALUE_SUFFIXES = ("St", "Mt", "Ave", "Rd", "Jr", "Sr")
_TITLE = re.compile(_WORD_BEFORE + "(" + "|".join(VALUE_TITLES) + r")\.(?=\s+([^\W\d_][\w'\-]*))")
_SUFFIX_AT_END = re.compile(_WORD_BEFORE + "(" + "|".join(VALUE_SUFFIXES) + r")\.$")
_PLAIN_NAME = re.compile(r"[^\W_][\w'\- ]*")
_TEXT_OPS = {"<": "before", "<=": "on or before", ">": "after", ">=": "on or after"}


def _parse_count(raw: Mapping[str, Any]) -> tuple[str, Any, str | None] | None:
    """A count statement's read, key (or _NO_KEY) and project, or None when its
    shape is wrong. It holds ``count``, and a ``project`` (left out, it is
    null); ``text`` and ``facts`` only as null or empty, since code writes
    the sentence and makes the fact. ``count`` holds a read id and at most a
    key a counts entry can have."""
    count, project = raw.get("count"), raw.get("project")
    if not set(raw) <= _COUNT_STATEMENT_FIELDS or not (project is None or isinstance(project, str)):
        return None
    if raw.get("text") is not None or raw.get("facts") not in (None, [], ()):
        return None
    if not isinstance(count, Mapping) or not set(count) <= _COUNT_FIELDS:
        return None
    read = count.get("read")
    if not (isinstance(read, str) and _READ_ID.fullmatch(read)):
        return None
    key = count.get("key", _NO_KEY)
    if key is not _NO_KEY and not (
        key is None or isinstance(key, (str, bool)) or _num(key) is not None
    ):
        return None
    return read, key, project


def _count_statement(
    raw: Mapping[str, Any], position: int, context: _Context, inherited: str | None
) -> tuple[Statement | None, list[Reason]]:
    """Check a count statement and write its sentence from its read (#694).

    It rests on one fact Channel makes from the read itself: the read's
    ``total``, or the ``rows`` of the counts entry its key names. The
    sentence is written from the read's own filters, so it says exactly what
    the read counted. It must pass the text rules a model's text must.
    """
    parsed = _parse_count(raw)
    if parsed is None:
        return None, [Reason("shape", position, None)]
    read_id, key, project = parsed
    read = context.reads.get(read_id)
    result = read.result if read is not None and isinstance(read.result, Mapping) else None
    if key is _NO_KEY:
        stored = _num(result.get("total")) if result is not None else None
        fact = Fact(read_id, "total", int(stored) if stored is not None else -1)
    else:
        entry = _count_entry(result, key) if result is not None else None
        stored = _num(entry.get("rows")) if entry is not None else None
        fact = Fact(read_id, "count", int(stored) if stored is not None else -1, key=key)
    cite = _cite(fact, 1, context)
    if cite.problem is not None:
        return None, [Reason(cite.problem, position, None)]
    assert cite.result is not None  # a cite with no problem has its read's result
    text, code = _count_text(cite.args, cite.result, fact)
    if code is not None:
        return None, [Reason(code, position, None)]
    # v2 §7 (a): the total or entry counts every matching row, given or not,
    # unless the read could not compare some of them.
    exact = frozenset() if _truthy(cite.result.get("not_compared")) else frozenset({read_id})
    statement = Statement(text=text, project=project, facts=(fact,), exact_reads=exact)
    check = _StatementCheck(statement, position, context, inherited)
    check.counted = True
    check._projects()
    return (statement if not check.reasons else None), check.reasons


def _order_statement(
    raw: Mapping[str, Any], position: int, context: _Context, inherited: str | None
) -> tuple[Statement | None, list[Reason]]:
    """Check an order statement and write its sentence from its read's first row (#711)."""
    parsed = _parse_order(raw)
    if parsed is None:
        return None, [Reason("shape", position, None)]
    read_id, name, project = parsed
    read = context.reads.get(read_id)
    if read is None:
        return None, [Reason("unknown_read", position, None)]
    if read.result is None:
        return None, [Reason("read_failed", position, None)]
    written = _order_text(read, name)
    if isinstance(written, str):
        return None, [Reason(written, position, None)]
    text, facts, exact = written
    statement = Statement(
        text=text,
        project=project,
        facts=facts,
        exact_reads=frozenset({read_id}) if exact else frozenset(),
    )
    check = _StatementCheck(statement, position, context, inherited)
    check.counted = True  # no pronoun carries a project: read as an earlier one's
    check._projects()
    return (statement if not check.reasons else None), check.reasons


def _parse_order(raw: Mapping[str, Any]) -> tuple[str, str | None, str | None] | None:
    """An order statement's read, name column (or None) and project, or None
    when its shape is wrong. Text and facts only as null or empty."""
    order, project = raw.get("order"), raw.get("project")
    if not set(raw) <= _ORDER_STATEMENT_FIELDS or not (project is None or isinstance(project, str)):
        return None
    if raw.get("text") is not None or raw.get("facts") not in (None, [], ()):
        return None
    if not isinstance(order, Mapping) or not set(order) <= _ORDER_FIELDS:
        return None
    read, name = order.get("read"), order.get("name")
    if not (isinstance(read, str) and _READ_ID.fullmatch(read)):
        return None
    if name is not None and not isinstance(name, str):
        return None
    return read, name, project


def _order_text(read: RecordedRead, name: str | None) -> tuple[str, tuple[Fact, ...], bool] | str:
    """An order statement's sentence, facts and whether its read is exact for
    it (§7 (b)), or the reason code when it can't be said."""
    args = read.args if isinstance(read.args, Mapping) else _EMPTY
    result = read.result if isinstance(read.result, Mapping) else None
    sort = args.get("sort")
    raw_where = args.get("where")
    if (
        read.tool != "rows"
        or result is None
        or not (isinstance(sort, (list, tuple)) and sort and isinstance(sort[0], str))
        or args.get("text") is not None
        or args.get("count_by") is not None
        or not (
            raw_where is None
            or (
                isinstance(raw_where, (list, tuple))
                and all(isinstance(where, Mapping) for where in raw_where)
            )
        )
    ):
        return "order_unwritable"
    key = sort[0]
    descending = key.startswith("-")
    column = key[1:] if descending else key
    if name == column:
        name = None  # the value is the sort column's own: nothing names the row
    empty = result.get("empty_columns")
    empty_names = [empty] if isinstance(empty, str) else _texts_in(empty)
    unreadable = _truthy(empty) and not isinstance(empty, (str, list, tuple))
    if (
        _truthy(result.get("not_ordered"))
        or _truthy(result.get("not_compared"))
        or unreadable
        or column in empty_names
    ):
        return "order_unsure"
    rows = _as_list(result.get("rows"))
    first = rows[0] if rows and isinstance(rows[0], Mapping) else None
    filters = _said_once(list(raw_where or ()))
    columns = set(_column_names(args, result))
    named = [column] if name is None else [column, name]
    if (
        first is None
        or not isinstance(first.get("ref"), str)
        or any("." in part or part not in columns or part not in first for part in named)
        or any(where.get("field") not in columns for where in filters)
    ):
        return "order_unwritable"
    value = first[column]
    kind = _order_kind(value)
    column_words = _said_name(column)
    nouns = _row_nouns(result)
    conditions = [_filter_words(where, True, False) for where in filters]
    name_value = first.get(name) if name is not None else None
    name_words = None if name is None else _name_words(name_value)
    if (
        kind is None
        or column_words is None
        or nouns is None
        or any(condition is None for condition in conditions)
        or (name is not None and name_words is None)
    ):
        return "order_unwritable"
    # The partner sorts (§4.2); Channel still never calls the first row the
    # highest while a later row it gave is higher, or of another kind. A row
    # given twice is one row, and one with nothing there is no rival.
    later = [
        other.get(column)
        for other in rows[1:]
        if isinstance(other, Mapping) and other.get("ref") != first["ref"]
    ]
    held = [other for other in later if not _nothing(other)]
    if any(_order_kind(other) != kind or _beyond(kind, descending, value, other) for other in held):
        return "order_unsure"
    one, many = nouns
    word = ORDER_WORDS[(kind, descending)]
    said = _order_value(value)
    second: Any = later[0] if later else _NO_ROW
    if name_words is None:
        body = f"the {word} {column_words} is {said}"
    else:
        body = f"{name_words} has the {word} {column_words}, {said}"
        if second is not _NO_ROW and _same_value(value, second):
            body += f", as does at least one other {one}"
    prefix = (
        f"Of the {many} that {' and '.join(str(c) for c in conditions)}, " if conditions else ""
    )
    text = f"{prefix}{body}."
    text = text[0].upper() + text[1:]
    checked = _dashes(_nfkc(text))
    if (
        len(text) > MAX_TEXT_CHARS
        or _outside_allowlist(text)
        or _WEB.search(checked)
        or _MARKUP.search(checked)
    ):
        return "order_unwritable"
    ref = str(first["ref"])
    facts = [Fact(read.id, "cell", value, row=ref, column=column)]
    if name is not None:
        facts.append(Fact(read.id, "cell", name_value, row=ref, column=name))
    total = _num(result.get("total"))
    # §7 (b): no where (the search and not_ordered are refused above), and
    # a second row that differs, or the only matching row.
    differs = second is not _NO_ROW and _differs(value, second)
    exact = not raw_where and (total == 1 or differs)
    return text, tuple(facts), exact


_NO_ROW: Any = object()  # no second row given
_WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_OrderKey = tuple[str, Any, "datetime | None"]


def _order_key(value: Any) -> _OrderKey | None:
    """What an order compares: ("number", a finite Decimal, None), or
    ("date", its day, its instant when it has a clock and an offset) for a
    §4.2 date or time that is real and whose weekday fits; else None."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = _num(value)
        return ("number", number, None) if number is not None else None
    if not (isinstance(value, str) and _ORDER_DATE.fullmatch(value)):
        return None
    weekday, _, iso = value.rpartition(" ")
    try:
        if "T" in iso:
            moment = datetime.fromisoformat(iso.replace("Z", "+00:00"))
            day, instant = moment.date(), moment if moment.tzinfo is not None else None
        else:
            day, instant = date.fromisoformat(iso), None
    except ValueError:
        return None
    if weekday and _WEEKDAY_NAMES[day.weekday()] != weekday:
        return None
    return "date", day, instant


def _order_kind(value: Any) -> str | None:
    """ "number", "date" (a §4.2 date or time) or None for any other value."""
    key = _order_key(value)
    return key[0] if key is not None else None


def _nothing(value: Any) -> bool:
    """Nothing there (§4.2): null, absent or blank."""
    return value is None or (isinstance(value, str) and not value.strip())


def _order_value(value: Any) -> str:
    """A number or a date as the sentence writes it: a date exactly as given,
    a number as the partner wrote it but never with an exponent."""
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value)
    if value == 0:
        return "0"
    text = repr(value)
    return format(Decimal(text), "f") if "e" in text.casefold() else text


def _name_words(value: Any) -> str | None:
    """The cell naming the first row: a real date as given, other text quoted
    (as a filter value is), or None when it can't be said. A number names no
    row ("12.5 has the highest kwh" reads as an amount), and nor does a text
    shaped as a date that is not real or whose weekday is wrong."""
    if _order_kind(value) == "date":
        return str(value)
    if not isinstance(value, str) or not value.strip() or _ORDER_DATE.fullmatch(value):
        return None
    return _quoted(value)


def _row_nouns(result: Mapping[str, Any]) -> tuple[str, str] | None:
    row_is = result.get("row_is")
    one = row_is.get("one") if isinstance(row_is, Mapping) else None
    many = row_is.get("many") if isinstance(row_is, Mapping) else None
    words = [" ".join(word.split()) if isinstance(word, str) else "" for word in (one, many)]
    if not all(_plain_noun(word) for word in words):
        return None
    return words[0], words[1]


def _same_value(first: Any, second: Any) -> bool:
    """The same value, for saying a tie: equal numbers, or the same text."""
    a, b = _order_key(first), _order_key(second)
    if a is None or b is None or a[0] != b[0]:
        return False
    return bool(a[1] == b[1]) if a[0] == "number" else first == second


def _beyond(kind: str, descending: bool, first: Any, other: Any) -> bool:
    """``other``, of ``first``'s kind, is further along the order than it:
    higher or later when sorted down, lower or earlier when up. Two times
    with offsets by their instant, any other date by its day."""
    a, b = cast(_OrderKey, _order_key(first)), cast(_OrderKey, _order_key(other))
    if kind == "date" and a[2] is not None and b[2] is not None:
        mine, theirs = a[2], b[2]
    else:
        mine, theirs = a[1], b[1]
    return bool(theirs > mine) if descending else bool(theirs < mine)


def _differs(first: Any, second: Any) -> bool:
    """The second row's value is not the first's, for exactness: nothing
    there differs, and a date differs only by its day. ``second`` is of
    ``first``'s kind or nothing (the caller refused any other)."""
    if _nothing(second):
        return True
    a, b = cast(_OrderKey, _order_key(first)), cast(_OrderKey, _order_key(second))
    return bool(a[1] != b[1])


def _count_text(
    args: Mapping[str, Any], result: Mapping[str, Any], fact: Fact
) -> tuple[str, str | None]:
    """The sentence a count statement says, or a reason code when it can't be said."""
    number = int(fact.value)
    raw_where, search = args.get("where"), args.get("text")
    # Arguments in a shape §4.2 doesn't have can't be said: fail closed.
    if (
        number < 0
        or (
            raw_where is not None
            and not (
                isinstance(raw_where, (list, tuple))
                and all(isinstance(where, Mapping) for where in raw_where)
            )
        )
        or (search is not None and not isinstance(search, str))
    ):
        return "", "count_unwritable"
    filters = _said_once(list(raw_where or ()))
    if fact.kind == "count":
        filters.append({"field": args.get("count_by"), "op": "=", "value": fact.key})
    # Any not_compared at all, as the text path reads it (_truthy).
    at_least = _truthy(result.get("not_compared"))
    if number == 0:
        empty = result.get("empty_columns")
        empty_names = [empty] if isinstance(empty, str) else _texts_in(empty)
        unreadable = _truthy(empty) and not isinstance(empty, (str, list, tuple))
        filtered = {where.get("field") for where in filters}
        # No "!=" here: v2 §4.2 makes it the exact opposite of "=", so a row
        # with nothing in the column matches it and a zero is every row (#705).
        if at_least or unreadable or any(name in filtered for name in empty_names):
            return "", "count_unsure"
    # Only a column the read's answer bears out is named (see _column_names):
    # the model chose the arguments, and a made-up column is no column.
    columns = set(_column_names(args, result))
    if any(where.get("field") not in columns for where in filters):
        return "", "count_unwritable"
    row_is = result.get("row_is")
    one = row_is.get("one") if isinstance(row_is, Mapping) else None
    many = row_is.get("many") if isinstance(row_is, Mapping) else None
    words = [" ".join(word.split()) if isinstance(word, str) else "" for word in (one, many)]
    if not all(_plain_noun(word) for word in words):
        return "", "count_unwritable"
    if isinstance(search, str) and search.strip():
        quoted = _quoted(search)
        if quoted is None:
            return "", "count_unwritable"
    else:
        quoted = None
    text = _count_sentence(number, words[0], words[1], quoted, filters, at_least)
    if text is None or len(text) > MAX_TEXT_CHARS or _outside_allowlist(text):
        return "", "count_unwritable"
    # The web and markup rules read the NFKC copy, as they do for a model's text.
    checked = _dashes(_nfkc(text))
    if _WEB.search(checked) or _MARKUP.search(checked):
        return "", "count_unwritable"
    return text, None


def _said_once(filters: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The filters, each said once: less a filter given twice, and a
    ``contains`` that an ``=`` on its column with the very same value already
    implies. A filter on an empty cell ("have nothing in delivered") goes
    last, where it reads most plainly (#716)."""
    equal = {
        (where.get("field"), where.get("value"))
        for where in filters
        if where.get("op") == "=" and isinstance(where.get("value"), str)
    }
    kept: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    for where in filters:
        key = repr((where.get("field"), where.get("op"), where.get("value")))
        implied = (
            where.get("op") == "contains" and (where.get("field"), where.get("value")) in equal
        )
        if key in seen or implied:
            continue
        seen.add(key)
        kept.append(where)
    return sorted(kept, key=lambda where: where.get("value") is None)


def _count_sentence(
    number: int,
    one: str,
    many: str,
    search: str | None,
    filters: list[Mapping[str, Any]],
    at_least: bool,
) -> str | None:
    """The count in words: "2 reviews have status open.", "No reviews ...",
    'I found no review that says "x".', or None for a filter it can't say."""
    humble = number == 0 and search is not None
    plural = number != 1 and not humble
    conditions = [_filter_words(where, plural, number == 0) for where in filters]
    if any(condition is None for condition in conditions):
        return None
    said = [condition for condition in conditions if condition is not None]
    if humble:
        rest = "".join(f" and {condition}" for condition in said)
        return f"I found no {one} that says {search}{rest}."
    if search is not None:
        said.insert(0, f"{'hold' if plural else 'holds'} every word of {search}")
    word = many if plural else one
    if not said:
        if number == 0:
            return f"There are no {many}."
        verb = "are" if plural else "is"
        return f"There {verb} {'at least ' if at_least else ''}{number} {word}."
    subject = "No" if number == 0 else f"{'At least ' if at_least else ''}{number}"
    return f"{subject} {word} {' and '.join(said)}."


def _filter_words(where: Mapping[str, Any], plural: bool, zero: bool) -> str | None:
    """One filter as words ("have status open"), or None when it can't be said.

    ``zero``: the count is none, so a ``!=`` is said with "lack" rather
    than a second "not" ('No reviews lack status "closed".'). ``!=`` is the
    exact opposite of ``=`` (v2 §4.2): a row matches when none of its values
    in the column is the value, nothing there included, which is just what
    "do not have" and "lack" say, for a cell of several values too.
    """
    # The field is a column the read bears out (checked before), so a text.
    field, op, value = str(where.get("field")), where.get("op"), where.get("value")
    name = _said_name(field)
    if name is None:
        return None
    have = "have" if plural else "has"
    if op in ("=", "!=") and value is None:
        return f"{have} {'nothing' if op == '=' else 'something'} in {name}"
    if op == "in":
        if not (isinstance(value, (list, tuple)) and value):
            return None
        # Nothing last, so the list reads "a, b or nothing".
        ordered = [item for item in value if item is not None] + [
            item for item in value if item is None
        ]
        words = [_value_words(item) for item in ordered]
        if any(word is None for word in words):
            return None
        listed = [word for word in words if word is not None]
        joined = listed[0] if len(listed) == 1 else f"{', '.join(listed[:-1])} or {listed[-1]}"
        return f"{have} {name} {joined}"
    # §4.2: null only with =, != or inside in; a comparison with it says nothing.
    written = _value_words(value) if value is not None else None
    if written is None:
        return None
    if op == "=":
        return f"{have} {name} {written}"
    if op == "!=":
        if zero:
            return f"{'lack' if plural else 'lacks'} {name} {written}"
        return f"{'do' if plural else 'does'} not have {name} {written}"
    if op == "contains":
        return f"{have} {name} containing {written}"
    if op in _NUMBER_OPS and not isinstance(value, bool):
        words_for = _NUMBER_OPS if _num(value) is not None else _TEXT_OPS
        return f"{have} {name} {words_for[op]} {written}"
    return None


def _said_name(field: str) -> str | None:
    """A column as a sentence says it ("temp f"), or None when it can't be."""
    name = " ".join(re.sub(r"[_.]+", " ", field).split())
    if not (len(name) <= MAX_NAME_CHARS and _PLAIN_NAME.fullmatch(name)):
        return None
    return name


def _value_words(value: Any) -> str | None:
    """A filter value as the sentence writes it; None for one it can't write."""
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return "true" if value else "false"
    number = _num(value)
    if number is not None:
        return "0" if number == 0 else format(number.normalize(), "f")
    if isinstance(value, str) and value.strip():
        return _quoted(value)
    return None


# Channel owns this list: words a table's row word may not hold, since the
# sentence would read them as a claim ("no reviews", "reviews that are open").
ROW_WORD_STOPS = (
    "no",
    "not",
    "none",
    "zero",
    "all",
    "every",
    "each",
    "any",
    "both",
    "only",
    "that",
    "which",
    "who",
    "whose",
    "are",
    "is",
    "were",
    "was",
    "have",
    "has",
    "do",
    "does",
    "and",
    "or",
)
_ROW_WORD = re.compile(r"[^\W\d_]+(?:[ -][^\W\d_]+){0,2}")


def _plain_noun(word: str) -> bool:
    """A row word a count sentence may say: one to three words of letters
    (spaces or hyphens between), no word of ROW_WORD_STOPS or NUMBER_WORDS."""
    if len(word) > MAX_NAME_CHARS or not _ROW_WORD.fullmatch(word):
        return False
    parts = re.split(r"[ -]", word.casefold())
    return not any(part in ROW_WORD_STOPS or part in NUMBER_WORDS for part in parts)


def _excuse_title(match: re.Match[str]) -> str:
    """A title without its full stop, when the word after it is a name: capital,
    and no word of ROW_WORD_STOPS."""
    name = match.group(2)
    if name[:1].isupper() and name.casefold() not in ROW_WORD_STOPS:
        return match.group(1)
    return match.group(0)


def _quoted(text: str) -> str | None:
    """A text the model or the partner chose, quoted, or None when it could
    break out of its quotes, read as a sentence of its own, or run long."""
    # Only a value written exactly as it is compared: no spacing to tidy away.
    if text != " ".join(text.split()) or len(text) > MAX_FILTER_VALUE_CHARS:
        return None
    # A title's or a suffix's full stop ends no sentence (VALUE_TITLES).
    excused = _SUFFIX_AT_END.sub(r"\1", _TITLE.sub(_excuse_title, text))
    if _BREAKS_OUT.search(excused):
        return None
    return f'"{text}"'


# --- one statement -----------------------------------------------------------------


class _StatementCheck:
    """Every rule for one well-formed statement, emitting reasons in code order."""

    def __init__(
        self, statement: Statement, position: int, context: _Context, inherited: str | None
    ) -> None:
        self.statement = statement
        self.position = position
        self.context = context
        self.inherited = inherited
        # A count statement has no pronoun to carry a project by, and is read
        # as about the project an earlier statement declared (#694).
        self.counted = False
        self.reasons: list[Reason] = []
        # One copy of the text for every word and phrase rule: NFKC, with every
        # dash as "-". Positions below are positions in this copy.
        # The NFKC text before dashes become "-": same length, so positions
        # match; a hyphen is told from a dash here (_hyphen_compound).
        self.nfkc_text = _nfkc(statement.text)
        text = _dashes(self.nfkc_text)
        self.text = text
        self.quotes = [match.group()[1:-1] for match in _QUOTE.finditer(text)]
        # Quoted words are checked as quotes, and never again as numbers, dates
        # or names. The claim words ("none", "latest", "today", "all", offers,
        # project words) are still read inside quotes.
        self.masked = _QUOTE.sub(_blank_out, text)
        self.tokens = _tokens(self.masked)
        first = _FIRST_WORD.search(text)
        self.first_start = first.start() if first else -1
        self.cites = [_cite(fact, i, context) for i, fact in enumerate(statement.facts, start=1)]
        self.cell_cited = any(cite.fact.kind == "cell" for cite in self.cites)
        self._list()
        # Where a cited value or a cited cell's column name is written: the
        # words of Channel's newer claim lists inside them name it (see
        # OTHER_ROWS_WORDS).
        self.name_spans = self._name_spans()
        form = _WORD_SEARCH_FORM.fullmatch(text.strip())
        self.form_words = _norm(form.group("quote")[1:-1]) if form else None
        self.universal = _UNIVERSAL.search(text) is not None
        self.other_rows = self._claimed(_OTHER_ROWS) or any(
            not self._named(*m.span(1)) for m in _ONLY_FIRST.finditer(text)
        )
        zero_facts = [
            cite.fact.kind
            for cite in self.cites
            if cite.fact.kind in ("total", "count") and _num(cite.fact.value) == 0
        ]
        self.zero_total = "total" in zero_facts
        # The limit of a cutoff the question sets, when the statement is its
        # one fixed wording (_form_limit).
        self.form_limit = self._form_limit() if context.cutoffs else None
        # A claim of none: its words (the word-search form's own "no" aside),
        # a negation (#707), a universal word, or any cited total or count of 0.
        triggered = self.form_words is None and (self._none_triggered() or self._negation_claimed())
        self.none_claimed = triggered or self.universal or self.other_rows or len(zero_facts) > 0
        self.time_matches = list(_RELATIVE_TIME.finditer(text))
        # Each weekday written right beside a full date, by where it starts:
        # the calendar checks it, so the listing rules leave it alone.
        self.weekday_pairs = _weekday_pairs(text, self.listing.dates)
        # Each date written out, by its span in the masked text: checked whole
        # against the listed dates, never word by word, and never a count.
        self.written_dates = [
            (match.start(), match.end(), _written(match))
            for match in _WRITTEN_DATE.finditer(self.masked)
        ]
        self.ascending = self._order_claimed(_ASCENDING) or self._claimed(_ASCENDING_BOUND)
        self.descending = self._order_claimed(_DESCENDING) or self._claimed(_DESCENDING_BOUND)
        self.either_way = (
            self._order_claimed(_EITHER_WAY)
            or self._claimed(_EITHER_WAY_BOUND)
            or self._est_claimed()
        )
        # What the text says, read with the check's own parsers, and a copy
        # with every number, date and time marked (see _JOINED).
        self._read_said()
        # Cells of one column from several rows, by that table and column.
        self.spread = self._spread()
        self.ranged = (self._claimed(_RANGE) and not self._one_row()) or (
            bool(self.spread) and self._joined()
        )
        self.summarized = self._summary_claimed()
        # Project words are left to the project rules: a digit in a project's
        # id or name is not a number or a count, nor its capital a name.
        found = _project_hits(text, context.projects)
        found.extend((m.start(), m.end(), None) for m in _GENERIC.finditer(text))
        kept = _resolve(found)
        self.mentioned = [owner for _, _, owner in kept if owner is not None]
        self.generic = any(owner is None for _, _, owner in kept)
        self.project_word_spans = [(start, end) for start, end, _ in kept]

    def add(self, code: str, fact: int | None = None) -> None:
        self.reasons.append(Reason(code, self.position, fact))

    def run(self) -> list[Reason]:
        if _WEB.search(self.text):
            self.add("web_address")
        if _MARKUP.search(self.text):
            self.add("markup")
        for cite in self.cites:
            if cite.problem is not None:
                self.add(cite.problem, cite.position)
        self._unlisted()
        self._counts()
        self._none()
        self._superlatives()
        self._unnamed_rows()
        self._relative_time()
        if not all(self.weekday_pairs.values()):
            self.add("weekday_mismatch")
        self._left_out()
        self._incomplete()
        self._projects()
        if _OFFER.search(self.text):
            self.add("offer")
        # Only a count statement may give a count (#694): one reason per
        # cited total or count, or else one for a count in words.
        counted = [cite for cite in self.cites if cite.fact.kind in ("total", "count")]
        for cite in counted:
            self.add("count_in_text", cite.position)
        if not counted and (self._claimed(_COUNT_PHRASES) or self._counts_rows()):
            self.add("count_in_text")
        return self.reasons

    # --- what the statement lists ---

    def _list(self) -> None:
        """The statement's listed text values, numbers, times and words."""
        strings: list[str] = []
        numbers: set[Decimal] = set()
        for cite in self.cites:
            for leaf in [*_leaves(cite.fact.value), cite.fact.key]:
                if isinstance(leaf, str):
                    strings.append(leaf)
                elif (number := _num(leaf)) is not None:
                    numbers.add(number)
        # All the listed text is read as one, each value apart from the next by a
        # NUL: no word, number, date or quote can run across it, and a
        # statement's text can't hold one.
        self.listing = self.context.listing(_SEPARATOR.join(dict.fromkeys(strings)))
        self.listed_numbers = numbers | self.listing.numbers
        self.listed_times = self.listing.times
        self.listed_words = self.listing.words
        self.listed_weekdays = self.listing.weekdays
        # Names may also come from a cited read's title, and a cited rows read's
        # column names: those its answer bears out (see _column_names), and a
        # cited cell's own (a nested one's parts too) when the cell holds the
        # value cited.
        self.name_words = set(self.listed_words)
        for cite in self.cites:
            title = cite.result.get("title") if cite.result is not None else None
            if isinstance(title, str):
                self.name_words.update(self.context.listing(title).words)
            column = cite.fact.column
            if column and cite.rows_result and cite.problem is None and cite.fact.value is not None:
                self.name_words.update(_column_words(column))
        cited = {cite.fact.read: cite for cite in self.cites if cite.rows_result is not None}
        for read, cite in cited.items():
            result = cast(Mapping[str, Any], cite.rows_result)
            self.name_words.update(self.context.columns_of(read, cite.args, result))
        # The clock's weekday counts only when no cell is cited (see _dates).
        self.clock_weekdays = {
            str(cite.fact.value).casefold()[:3]
            for cite in self.cites
            if not self.cell_cited and cite.fact.kind == "clock" and cite.fact.field == "weekday"
        }

    # --- nothing unlisted ---

    def _unlisted(self) -> None:
        found: set[str] = set()
        skip_until = -1  # the end of an am/pm read as part of the time before it
        for index, token in enumerate(self.tokens):
            if (
                token.start < skip_until
                or self._in_project_word(token)
                or self._in_written_date(token)
            ):
                continue
            if _odd_numeral(token.text):
                if not self._listed_word(token.text):
                    found.add("unlisted_number")
            elif token.kind == "date":
                if token.text not in self.listing.dashed:
                    found.add("unlisted_date")
            elif token.kind == "time":
                time, skip_until = _time_value(token, self.masked)
                if time is None or not self._time_listed(time):
                    found.add("unlisted_date")
            else:
                code = self._word_code(index)
                if code is not None:
                    found.add(code)
        listed = self.listing.dates
        if any(not (w.well_formed and w.names(listed)) for _, _, w in self.written_dates):
            found.add("unlisted_date")
        # NFKC folds some numerals (full-width digits) into ASCII ones, so the
        # statement as written is looked at for them too.
        for token in _tokens(_QUOTE.sub(_blank_out, self.statement.text)):
            if _odd_numeral(token.text) and not self._listed_word(token.text):
                found.add("unlisted_number")
        # The word-search form's quote is the search words, checked by the none rule.
        if self.form_words is None and self.quotes:
            for words in dict.fromkeys(_norm(quote) for quote in self.quotes):
                pattern = re.compile(_WORD_BEFORE + re.escape(words) + _WORD_AFTER)
                folded = self.listing.folded
                if not words or not (words in folded and pattern.search(folded)):
                    found.add("unlisted_quote")
        codes = (
            "unlisted_number",
            "cutoff_form",
            "unlisted_date",
            "unlisted_name",
            "unlisted_quote",
        )
        for code in codes:
            if code in found:
                self.add(code)

    def _in_project_word(self, token: _Token) -> bool:
        return any(start <= token.start < end for start, end in self.project_word_spans)

    def _in_written_date(self, token: _Token) -> bool:
        return any(start <= token.start < end for start, end, _ in self.written_dates)

    def _word_code(self, index: int) -> str | None:
        """The unlisted code a number or word token earns, if any."""
        token = self.tokens[index]
        number = _token_number(self.tokens, index)
        if number is not None:
            if number in self.listed_numbers or number == self.form_limit:
                return None
            asked = any(number == value for _, value, _ in self.context.cutoffs)
            return "cutoff_form" if asked else "unlisted_number"
        folded = token.text.casefold()
        if (
            _ASCII_DIGIT.search(token.text)  # 40k, 10am, v2, 3rd
            or folded in UNLISTABLE_NUMBER_WORDS
            or self._is_magnitude(index)
        ):
            return None if self._listed_word(token.text) else "unlisted_number"
        zone = _POSSESSIVE.sub("", folded)
        if zone in ZONE_WORDS:
            # A time zone ("UTC's" too): it claims a time at offset zero.
            listed = self.listing.zero_offset or zone in self.listed_words
            return None if listed else "unlisted_date"
        if token.start in self.weekday_pairs:
            return None  # paired with its date: right says nothing new, wrong is its own rule
        weekday = self._weekday(token)
        if weekday is not None:
            listed = weekday in self.listed_weekdays or weekday in self.clock_weekdays
            return None if listed else "unlisted_name"
        if self._is_month(index):
            return None if folded in self.listed_words else "unlisted_date"
        if token.text in DEGREE_UNITS and self._after_degree_sign(token.start):
            return None  # a unit: "58.9°F"
        return "unlisted_name" if self._is_unlisted_name(token) else None

    def _form_limit(self) -> Decimal | None:
        """The limit a statement says back in a cutoff's one fixed wording, or None.

        The statement cites one fact: the total of a ``rows`` read with exactly
        one ``where`` filter, on a number compared with >, >=, < or <=, and no
        word search. The filtered column's name holds no word of
        CUTOFF_COLUMN_STOPS and no digit, camel-case pieces included. The
        question sets that op and value, with no unit or a unit that is a
        whole part of the column's name between "_", "-", "." and spaces
        ("°f" counts as "f"). And the statement is :func:`_cutoff_form` for
        that read, with the filter's value as its limit.
        """
        if len(self.cites) != 1:
            return None
        cite = self.cites[0]
        result = cite.rows_result
        count = _num(cite.fact.value)
        where = cite.args.get("where")
        if (
            cite.fact.kind != "total"
            or result is None
            or count is None
            or count != count.to_integral_value()
            or cite.args.get("text") is not None
            or not (isinstance(where, (list, tuple)) and len(where) == 1)
            or not isinstance(where[0], Mapping)
        ):
            return None
        field, op, value = where[0].get("field"), where[0].get("op"), _num(where[0].get("value"))
        if not isinstance(field, str) or op not in CUTOFF_WORDS.values() or value is None:
            return None
        if any(
            word in CUTOFF_COLUMN_STOPS or _ASCII_DIGIT.search(word)
            for word in _column_words(field)
        ):
            return None
        # A unit must be a whole part of the column's name, never a camel-case
        # piece of one ("Wh" of "kWh").
        parts = set(re.split(r"[\s_.\-]+", _nfkc(field).casefold()))
        if not any(
            (asked_op, asked_value) == (op, value)
            and (unit is None or unit.removeprefix("\u00b0") in parts)
            for asked_op, asked_value, unit in self.context.cutoffs
        ):
            return None
        form = _cutoff_form(self.text, result, field, str(op), int(count))
        return value if form is not None and Decimal(form.group("limit")) == value else None

    def _time_listed(self, time: _TimeValue) -> bool:
        """A listed time with that hour and minute, and that second when one is given."""
        hour, minute, second = time
        return any(
            (hour, minute) == (listed_hour, listed_minute) and second in (None, listed_second)
            for listed_hour, listed_minute, listed_second in self.listed_times
        )

    def _listed_word(self, word: str) -> bool:
        return _nfkc(word).casefold() in self.listed_words

    def _is_magnitude(self, index: int) -> bool:
        """A scale word anywhere, or a short suffix right after a number."""
        word = self.tokens[index].text.casefold()
        if word in SCALE_WORDS:
            return True
        before = self.tokens[index - 1] if index > 0 else None
        return word in SCALE_SUFFIXES and before is not None and _is_number_like(before)

    def _weekday(self, token: _Token) -> str | None:
        """The short weekday a word names: a full name in any case, a short one capitalised."""
        word = _POSSESSIVE.sub("", token.text)
        folded = word.casefold()
        if folded in WEEKDAYS:
            return WEEKDAYS[folded]
        return folded if word[0].isupper() and folded in _WEEKDAY_SHORTS else None

    def _is_month(self, index: int) -> bool:
        folded = self.tokens[index].text.casefold()
        if folded in MONTH_WORDS:
            return True
        return folded in AMBIGUOUS_MONTHS and any(
            self._numberish(beside) for beside in (index - 1, index + 1)
        )

    def _numberish(self, index: int) -> bool:
        """A number, a number word or ordinal, or a word with a digit, at ``index``."""
        if not 0 <= index < len(self.tokens):
            return False
        token = self.tokens[index]
        return (
            _token_number(self.tokens, index) is not None
            or _ASCII_DIGIT.search(token.text) is not None
        )

    def _after_degree_sign(self, start: int) -> bool:
        """A degree sign sits right before ``start``, or one space before it."""
        return (
            self.masked[start - 1 : start] == "\u00b0"
            or self.masked[start - 2 : start] == "\u00b0 "
        )

    def _is_unlisted_name(self, token: _Token) -> bool:
        """A name, and not one the facts, a cited title or a cited read's column names hold.

        A word with a non-ASCII letter is always a name. Otherwise a word is a
        name when any of its letters is upper case; a word whose first letter
        is its only capital is exempt at the start of a sentence, and a word
        of ABBREVIATIONS, in that exact case, is never a name.
        """
        word = token.text
        if _POSSESSIVE.sub("", word) in ABBREVIATIONS:
            return False
        if not _has_non_ascii_letter(word):
            if not any(ch.isupper() for ch in word) or _I_FORM.fullmatch(word):
                return False
            sentence_case = word[0].isupper() and not any(ch.isupper() for ch in word[1:])
            if sentence_case and (
                token.start == self.first_start or self._starts_sentence(token.start)
            ):
                return False
        return _POSSESSIVE.sub("", word).casefold() not in self.name_words

    def _starts_sentence(self, start: int) -> bool:
        before = self.text[:start]
        if not _AFTER_SENTENCE_END.search(before):
            return False
        abbreviation = _NOT_SENTENCE_END.search(before)
        if abbreviation is None:
            return True
        # "No." that answers the question ends its sentence ("No. There are
        # none."); anywhere else it is the abbreviation ("No. 4").
        at = abbreviation.start()
        return abbreviation.group().casefold().startswith("no.") and (
            at == self.first_start or bool(_AFTER_SENTENCE_END.search(self.text[:at]))
        )

    # --- counts ---

    def _counts(self) -> None:
        for cite in self.cites:
            if cite.fact.kind not in ("total", "count"):
                continue
            number = cast(Decimal, _num(cite.fact.value))  # shape made it a number
            if self.form_words is not None and number == 0:
                continue  # the word-search form is checked by the none rule
            result = cite.rows_result
            places = [
                i
                for i, token in enumerate(self.tokens)
                if not (self._in_project_word(token) or self._in_written_date(token))
                and _renders(self.tokens, i, number)
                and not self._answering_no(i)
            ]
            # "No review is closed" and "no reviews are closed" both name 0.
            nouns = (
                [_row_noun(result, False), _row_noun(result, True)]
                if number == 0
                else [_row_noun(result, number != 1)]
            )
            named = all(
                any(
                    noun and (_noun_after(self.tokens, i, noun) or _none_of(self.tokens, i, noun))
                    for noun in nouns
                )
                for i in places
            )
            if not (places and named):
                self.add("count_noun", cite.position)
            uncompared = result is not None and _truthy(result.get("not_compared"))
            if uncompared and not any(self._at_least_before(i) for i in places):
                self.add("at_least", cite.position)

    def _answering_no(self, index: int) -> bool:
        """A "No" that answers the question ("No, there are none."): it starts a
        sentence and a mark follows it, so it gives no count."""
        token = self.tokens[index]
        return (
            token.text.casefold() == "no"
            and (token.start == self.first_start or self._starts_sentence(token.start))
            and _ANSWER_MARK.match(self.masked, token.end) is not None
        )

    def _at_least_before(self, index: int) -> bool:
        before = [token.text.casefold() for token in self.tokens[max(index - 2, 0) : index]]
        return before == ["at", "least"]

    # --- none ---

    def _none_triggered(self) -> bool:
        """A word that claims none. The exact word-search form is checked by the caller."""
        for match in _NONE.finditer(self.text):
            ends_in_no = match.group().casefold().endswith("no")
            if ends_in_no and _NO_EXCEPTION_AFTER.match(self.text[match.end() :]):
                continue
            return True
        return False

    def _none(self) -> None:
        zeros = [
            cite
            for cite in self.cites
            if cite.fact.kind == "total"
            and cite.rows_result is not None
            and _num(cite.fact.value) == 0
        ]
        searches = [cite for cite in zeros if _search_text(cite.args) is not None]
        filtered = any(_filtered_zero(cite) for cite in zeros)
        claimed = (self.none_claimed and not filtered) or self.form_words is not None
        if claimed and not searches:
            self.add("none_unsupported")
        # After a word search, the form is the only wording, with its own words.
        if any(self.form_words != _search_text(cite.args) for cite in searches):
            self.add("word_search_none")

    # --- order ---

    def _order_claimed(self, pattern: re.Pattern[str]) -> bool:
        """An order word of ``pattern``: never the "least" of "at least", nor the
        "next" of a relative time such as "next week"."""
        for match in pattern.finditer(self.text):
            in_time = any(m.start() <= match.start() < m.end() for m in self.time_matches)
            at_least = match.group().casefold() == "least" and _AT_BEFORE.search(
                self.text[: match.start()]
            )
            if not (in_time or at_least):
                return True
        return False

    def _counts_rows(self) -> bool:
        """A number, or a word of COUNTING_BEFORE_ROWS, with a table's row word
        within the next two words ("3 reviews", "the one open review"): a count,
        whatever fact the number came from. Row words of every read count."""
        nouns = {
            noun
            for read in self.context.reads.values()
            if isinstance(read.result, Mapping)
            for many in (False, True)
            if (noun := _row_noun(read.result, many))
        }
        tokens = _tokens(self.text)
        for index, token in enumerate(tokens):
            if self._hyphen_compound(token):
                continue  # "one-off", "a 2-day trip"
            counting = token.text.casefold() in COUNTING_BEFORE_ROWS or (
                _token_number(tokens, index) is not None
            )
            if (
                counting
                and not self._named(token.start, token.end)
                and any(_noun_after(tokens, index, noun) for noun in nouns)
            ):
                return True
        return False

    def _hyphen_compound(self, token: _Token) -> bool:
        """The token and the word a real hyphen joins to it are a word of
        HYPHEN_COMPOUNDS, or a number and a word of HYPHEN_UNITS."""
        end = token.end
        if end >= len(self.nfkc_text) or self.nfkc_text[end] not in _REAL_HYPHENS:
            return False
        joined = _JOINED_WORD.match(self.nfkc_text, end + 1)
        if joined is None:
            return False
        word = joined.group().casefold()
        if f"{token.text.casefold()}-{word}" in HYPHEN_COMPOUNDS:
            return True
        return token.kind == "number" and word in HYPHEN_UNITS

    def _cited_names(self, columns: bool = True) -> set[str]:
        """Each cited value's text, and, with ``columns``, each cited cell's
        column name (as written, and with "_", "-", "." and camel case as
        spaces)."""
        names: set[str] = set()
        for cite in self.cites:
            # Only a cell the read bears out: a made-up column cited as null
            # names nothing.
            if (
                cite.fact.kind != "cell"
                or cite.problem is not None
                or cite.rows_result is None
                or cite.fact.value is None
            ):
                continue
            names.update(text for text in _strings(cite.fact.value) if text.strip())
            column = cite.fact.column
            if columns and column:
                names.add(column)
                names.add(re.sub(r"[_.\-]+", " ", _camel_parts(column)))
        return names

    def _name_spans(self) -> list[tuple[int, int]]:
        """Where the text writes a cited value, a cited cell's column name, or a
        phrase of CLAIM_WORD_EXCEPTIONS."""
        spans = [m.span() for m in _CLAIM_WORD_EXCEPTIONS.finditer(self.text)]
        for name in self._cited_names():
            spans.extend(_written_spans(_dashes(_nfkc(name)), self.text))
        return spans

    def _negation_claimed(self) -> bool:
        """A negation (NEGATION_WORDS and the rest, #707), read in a copy of
        the text with every apostrophe as "'", outside every quote of a cited
        value that holds another word: a value that is only "Missing" or "Not"
        hides no claim, and one written unquoted is borrowed, not quoted."""
        text = self.text.translate(_AS_APOSTROPHE)
        quotes = [m.span() for m in _QUOTE.finditer(self.text)]
        spans = [
            span
            for name in self._cited_names(columns=False)
            if _WORD_CHARACTER.search(_NEGATION.sub("", written := _negation_form(name)))
            for span in _written_spans(written, text)
            if any(qs <= span[0] and span[1] <= qe for qs, qe in quotes)
        ]
        marked = any(
            LEFT_OUT_MARKER in value for cite in self.cites for value in cite.stored_strings()
        )
        # "run out" is backed by a cited cell of 0 (#716): the zero says it.
        zero = any(
            cite.fact.kind == "cell" and cite.problem is None and _num(cite.fact.value) == 0
            for cite in self.cites
        )
        return any(
            not any(s <= m.start() and m.end() <= e for s, e in spans)
            and not (
                marked
                and _LEFT_OUT_SAID.fullmatch(m.group())
                and _NUMBER_BEFORE.search(text, 0, m.start())
            )
            and not (zero and _RUN_OUT.fullmatch(m.group()))
            for m in _NEGATION.finditer(text)
        )

    def _named(self, start: int, end: int) -> bool:
        return any(s <= start and end <= e for s, e in self.name_spans)

    def _claimed(self, pattern: re.Pattern[str]) -> bool:
        """A word of ``pattern`` outside every name span."""
        return any(not self._named(*m.span()) for m in pattern.finditer(self.text))

    def _est_claimed(self) -> bool:
        """A word ending in "est" that EST_EXCEPTIONS does not hold, outside every name."""
        return any(
            m.group().casefold() not in _EST_EXCEPTIONS and not self._named(*m.span())
            for m in _EST.finditer(self.text)
        )

    def _one_row(self) -> bool:
        """Every fact is a cell of one row: a range then spans that row's own
        values ("Its range is 3-5", from its low and high columns)."""
        rows = {cite.fact.row for cite in self.cites}
        return len(rows) == 1 and all(cite.fact.kind == "cell" for cite in self.cites)

    def _spread(self) -> dict[tuple[str, str], list[_Cite]]:
        """Each column (by its table) with number, date or time cells that the
        text says, cited from two or more rows, and those cells."""
        groups: dict[tuple[str, str], list[_Cite]] = {}
        for cite in self.cites:
            fact = cite.fact
            if fact.kind != "cell" or fact.row is None or fact.column is None:
                continue
            if not _dated_or_numeric(fact.value) or not self._says(fact.value):
                continue
            table = fact.row.rsplit("/", 1)[0]
            groups.setdefault((table, fact.column), []).append(cite)
        return {
            key: cites
            for key, cites in groups.items()
            if len({cite.fact.row for cite in cites}) > 1
        }

    def _joined(self) -> bool:
        """Two numbers, dates or times joined as a range ("3-6.5", "three to nine")."""
        return _JOINED.search(self.marked) is not None

    def _summary_claimed(self) -> bool:
        """A rough amount, or a word of SUMMARY_WORDS ("rose" in lower case
        only), outside every name span. A rough amount a cited value states
        word for word ("about two hundred") is that value's own."""
        rough = any(
            not self._named(*m.span()) and not self._rough_listed(m)
            for m in _ROUGH.finditer(self.text)
        )
        return rough or any(
            self._claimed(pattern) for pattern in (_ROUGH_MARKS, _SUMMARY, _SUMMARY_LOWER)
        )

    def _rough_listed(self, match: re.Match[str]) -> bool:
        """The rough word and the number after it, as a listed value writes them.
        _ROUGH matches only with a number ahead, so there is always a next word."""
        following = (self.text[match.end() :].split() or [""])[0].rstrip(",;:!?.")
        phrase = " ".join(f"{match.group()} {following}".casefold().split())
        return phrase in self.listing.folded

    def _unnamed_rows(self) -> None:
        """Values from several rows of one column need each row named: another
        cited cell of that row whose value the text says."""
        for (_, column), cites in self.spread.items():
            # The values being compared name no row.
            compared: set[Any] = set()
            for cite in cites:
                compared |= self._said_keys(cite.fact.value, strict=False)
            # A cell from the first row of a sorted read is named by its order.
            rows = {cite.fact.row for cite in cites if not _first_of_sort(cite, None)}
            keys = {ref: self._name_keys(str(ref), column) - compared for ref in rows}
            # What each row's own cell in this column says, for a pairing. Only
            # a text (a date, a title) can name its row this way: a bare number
            # names nothing ("The open ones score 6.5 and 3").
            own: dict[Any, set[Any]] = {}
            for cite in cites:
                said = self._said_keys(cite.fact.value, strict=False)
                own.setdefault(cite.fact.row, set()).update(
                    said if _num(cite.fact.value) is None else set()
                )
            for ref in rows:
                others: set[Any] = set()
                theirs: set[Any] = set()
                for other in rows - {ref}:
                    others |= keys[other]
                    theirs |= own.get(other, set())
                # Named by a value of its own no other of these rows shares, or
                # paired: its own text here is unique, and it is given beside
                # another cell of its row ("Wed 2026-12-23 used 25.3 kWh").
                paired = bool(own.get(ref, set()) - theirs) and bool(keys[ref])
                if not (keys[ref] - others or paired):
                    self.add("rows_unnamed")
                    return

    def _name_keys(self, ref: str, column: str) -> set[Any]:
        """What names row ``ref``: what the text writes of its other cited cells,
        read strictly (see _said_keys)."""
        keys: set[Any] = set()
        for cite in self.cites:
            fact = cite.fact
            if fact.kind != "cell" or fact.row != ref or fact.column == column:
                continue
            if cite.problem is None:
                keys |= self._said_keys(fact.value, strict=True)
        return keys

    def _read_said(self) -> None:
        """The numbers, dates and times the text writes, by the check's own
        parsers, and ``self.marked``: the text with each of them marked."""
        tokens = _tokens(self.text)
        marks = list(self.text)

        def mark(start: int, end: int, sign: str) -> None:
            marks[start:end] = sign * (end - start)

        self.said_numbers: set[Decimal] = set()
        self.said_dates: set[date] = set()
        self.said_times: set[_TimeValue] = set()
        skip_until = -1
        for index, token in enumerate(tokens):
            if token.start < skip_until:
                continue
            if token.kind == "date":
                day = _parse_date(token.text)
                if day is not None:
                    self.said_dates.add(day)
                mark(token.start, token.end, _DATE_MARK)
            elif token.kind == "time":
                time, skip_until = _time_value(token, self.text)
                if time is not None:
                    self.said_times.add(time)
                mark(token.start, max(token.end, skip_until), _TIME_MARK)
            else:
                number = _token_number(tokens, index)
                if number is not None:
                    self.said_numbers.add(number)
                    mark(token.start, token.end, _NUMBER_MARK)
        for match in _HOUR_AM_PM.finditer(self.text):
            hour = int(match.group(1))
            if 1 <= hour <= 12:
                pm = match.group(2).lower() == "p"
                self.said_times.add((hour % 12 + (12 if pm else 0), 0, None))
                mark(match.start(), match.end(), _TIME_MARK)
        for start, end, _ in self.written_dates:
            mark(start, end, _DATE_MARK)
        self.marked = "".join(marks)

    def _date_said(self, day: date) -> bool:
        return day in self.said_dates or any(
            written.names(frozenset({day})) for _, _, written in self.written_dates
        )

    def _says(self, value: Any) -> bool:
        """Read loosely, to count a cell as said: any number, date or time it
        holds that the text writes, in any form, with either sign."""
        number = _num(value)
        if number is not None:
            return number in self.said_numbers or -number in self.said_numbers
        for text in _strings(value):
            listing = self.context.listing(text)
            if listing.numbers & self.said_numbers or listing.times & self.said_times:
                return True
            if any(self._date_said(day) for day in listing.dates):
                return True
        return False

    def _said_keys(self, value: Any, *, strict: bool) -> set[Any]:
        """What the text writes of ``value``, as keys that two rows share when
        the text matched one thing for both: the number; each date it holds,
        by the ISO date written or the written date's place in the text; and,
        when ``strict``, its text whole, word for word (in its own case under
        four characters)."""
        keys: set[Any] = set()
        number = _num(value)
        if number is not None:
            if number in self.said_numbers:
                keys.add(("number", number))
            return keys
        for text in _strings(value):
            for day in self.context.listing(text).dates:
                if day in self.said_dates:
                    keys.add(("date", day))
                keys.update(
                    ("written", start, end)
                    for start, end, written in self.written_dates
                    if written.names(frozenset({day}))
                )
            written_text = _dashes(_nfkc(text)).strip()
            if strict and written_text:
                pattern = r"\s+".join(re.escape(word) for word in written_text.split())
                # From four characters a name matches whatever its case ("a
                # dentist check-up"); a shorter one ("A") only in its own.
                flags = re.IGNORECASE if len(written_text) >= 4 else 0
                if re.search(_WORD_BEFORE + pattern + _WORD_AFTER, self.text, flags):
                    keys.add(("text", written_text.casefold()))
        return keys

    def _superlatives(self) -> None:
        # Only an order statement puts rows in an order (#713): an order or
        # bound word in text is refused, whatever the text cites.
        if self.ascending or self.descending or self.either_way:
            self.add("order_in_text")
        # A range claims both ends, so it needs a sorted read each way.
        if self.ranged and not all(
            any(_first_of_sort(cite, descending) for cite in self.cites)
            for descending in (False, True)
        ):
            self.add("superlative_unsupported")
        if self.summarized:
            self.add("summary_unsupported")

    # --- time relative to the clock ---

    def _relative_time(self) -> None:
        claims = {_TIME_CLAIMS[_norm(m.group())] for m in self.time_matches}
        if not claims:
            return
        dated = self._dates()
        # Each claim has a date that fits it, and every listed date fits a claim.
        each_met = all(any(_fits(*claim, *pair) for pair in dated) for claim in claims)
        all_fit = all(any(_fits(*claim, *pair) for claim in claims) for pair in dated)
        vague = any(kind == "vague" for kind, _ in claims)
        if vague or not (each_met and all_fit):
            self.add("relative_day")

    def _dates(self) -> list[tuple[date | None, date]]:
        """The listed dates a relative time must fit, each with its read's today.

        When the statement cites a cell, only the dates in cited row values
        count: a cited clock says what today is, not that a row is due
        today. Clock dates count only when no cell is cited.
        """
        dated: list[tuple[date | None, date]] = []
        kind = "cell" if self.cell_cited else "clock"
        for cite in self.cites:
            if cite.fact.kind != kind:
                continue
            today = _clock_today(cite.result)
            for text in _strings(cite.fact.value):
                for match in _ISO_DATE.finditer(text):
                    day = _parse_date(match.group())
                    if day is not None:
                        dated.append((today, day))
        return dated

    # --- left-out numbers ---

    def _left_out(self) -> None:
        marked = any(
            LEFT_OUT_MARKER in text for cite in self.cites for text in cite.stored_strings()
        )
        if marked and (
            _LEFT_OUT_SAID.search(self.text) is None or _LONG_DIGIT_RUN.search(self.text)
        ):
            self.add("left_out_number")

    # --- every row ---

    def _incomplete(self) -> None:
        """A universal word about a read that did not give every row, with no total of 0."""
        if not (self.universal or self.other_rows) or self.zero_total:
            return
        if any(
            cite.rows_result is not None and cite.rows_result.get("complete") is not True
            for cite in self.cites
        ):
            self.add("incomplete_read")

    # --- projects ---

    def _projects(self) -> None:
        declared = self.statement.project
        projects = self.context.projects
        if declared is not None and declared not in {project.id for project in projects}:
            self.add("unknown_project")
        # A statement that declares no project but says "it" or "they" after one
        # that did is about that project, for the scope rules.
        carried = self.inherited if self.counted or _PRONOUN.search(self.text) else None
        effective = declared if declared is not None else carried
        wrong = unfiltered = False
        for group in self._rows_groups():
            scope, detail = _scope(group[0].rows_result)
            if scope == "none":
                wrong |= effective is not None or self.generic
            elif effective is None:
                continue  # every other scope allows a statement about no project
            elif scope == "one":
                wrong |= not (_known_project(detail) and detail == effective)
            elif scope == "column":
                wrong |= any(
                    cite.fact.kind == "cell" and not _row_names(cite.row, detail, effective)
                    for cite in group
                )
                unfiltered |= self._rests_on_totals(group) and not (
                    _filtered_to(group[0].args, detail, effective)
                    or _counted_for(group, detail, effective)
                )
            elif scope == "mixed":
                # No total or count, since no column says which rows are the
                # project's; and every cited row names the project itself.
                cells = [cite for cite in group if cite.fact.kind == "cell"]
                named_rows = {c.fact.row for c in cells if self._holds_project(c, effective)}
                wrong |= (
                    not cells
                    or any(cite.fact.kind in ("total", "count") for cite in group)
                    or any(cite.fact.row not in named_rows for cite in cells)
                )
            else:
                wrong = True  # an odd ``about`` can't be matched to a project
        if wrong:
            self.add("wrong_project")
        if unfiltered:
            self.add("project_total_unfiltered")
        named = list(self.mentioned)
        unresolved = False
        if self.generic:
            hint = self.context.station_hint
            owners = [p.id for p in projects if hint is not None and hint in p.stations]
            if len(owners) == 1:
                named.extend(owners)
            else:
                unresolved = True
        if any(project != declared for project in named):
            self.add("project_mention")
        if unresolved:
            self.add("unresolved_generic")

    def _rows_groups(self) -> list[list[_Cite]]:
        """The cites of each cited ``rows`` read, in first-cited order."""
        groups: dict[str, list[_Cite]] = {}
        for cite in self.cites:
            if cite.rows_result is not None:
                groups.setdefault(cite.fact.read, []).append(cite)
        return list(groups.values())

    def _rests_on_totals(self, group: list[_Cite]) -> bool:
        """The statement rests on this read's total, a count, "none" or an order."""
        claims = (
            self.none_claimed
            or self.form_words is not None
            or self.ascending
            or self.descending
            or self.either_way
            or self.ranged
            or self.summarized
        )
        return claims or any(cite.fact.kind in ("total", "count") for cite in group)

    def _holds_project(self, cite: _Cite, project_id: str) -> bool:
        """The cited cell names the project, after the longest-match resolution."""
        projects = self.context.projects
        return any(
            owner == project_id
            for text in cite.stored_strings()
            for _, _, owner in _resolve(_project_hits(_dashes(_nfkc(text)), projects))
        )


# --- rule helpers ------------------------------------------------------------------


def _says_none(text: str) -> bool:
    """A word of a claim of none anywhere in ``text``: the none, negation,
    universal and other-rows words, with no exemption. For a statement
    refused for its shape, whose rules never ran (#709)."""
    read = _dashes(_nfkc(text)).translate(_AS_APOSTROPHE)
    patterns = (_NONE, _NEGATION, _UNIVERSAL, _OTHER_ROWS, _ONLY_FIRST)
    return any(pattern.search(read) for pattern in patterns)


def _negation_form(name: str) -> str:
    """A cited value as the negation rule reads it: NFKC, every dash as "-"
    and every apostrophe as "'"."""
    return _dashes(_nfkc(name)).translate(_AS_APOSTROPHE)


def _written_spans(name: str, text: str) -> list[tuple[int, int]]:
    """Every place ``text`` writes ``name`` as whole words, case aside and with
    any run of spaces between its words."""
    pattern = r"\s+".join(re.escape(word) for word in name.split())
    if not pattern:
        return []
    anchored = f"{_WORD_BEFORE}{pattern}{_WORD_AFTER}"
    return [m.span() for m in re.finditer(anchored, text, re.IGNORECASE)]


def _row_noun(result: Mapping[str, Any] | None, many: bool) -> tuple[str, ...]:
    """The table's ``row_is`` word (§5.1), as lower-case words, or () when unusable."""
    row_is = result.get("row_is") if result is not None else None
    noun = row_is.get("many" if many else "one") if isinstance(row_is, Mapping) else None
    return _words(noun) if isinstance(noun, str) else ()


def _has_where(args: Mapping[str, Any]) -> bool:
    where = args.get("where")
    return isinstance(where, (list, tuple)) and len(where) > 0


def _filtered_zero(cite: _Cite) -> bool:
    """A total of 0 that can say "none": filtered by a column, every row compared."""
    result = cite.rows_result
    return (
        result is not None
        and _has_where(cite.args)
        and not _truthy(result.get("not_compared"))
        and not _truthy(result.get("empty_columns"))
    )


def _search_text(args: Mapping[str, Any]) -> str | None:
    """The normalised ``text`` argument of a read that searched by words alone."""
    text = args.get("text")
    if _has_where(args) or not isinstance(text, str) or not text.strip():
        return None
    return _norm(text)


def _first_of_sort(cite: _Cite, descending: bool | None) -> bool:
    """The cite is a cell in the first row of a read sorted by its column.

    ``descending`` names the direction; None takes either.
    """
    result = cite.rows_result
    if cite.fact.kind != "cell" or result is None or _truthy(result.get("not_ordered")):
        return False
    sort = cite.args.get("sort")
    if not (isinstance(sort, (list, tuple)) and sort and isinstance(sort[0], str)):
        return False
    key = sort[0]
    sorted_down = key.startswith("-")
    column = key[1:] if sorted_down else key
    rows = result.get("rows")
    return (
        (descending is None or sorted_down == descending)
        and column == cite.fact.column
        and isinstance(rows, (list, tuple))
        and len(rows) > 0
        and isinstance(rows[0], Mapping)
        and rows[0].get("ref") == cite.fact.row
    )


def _scope(result: Mapping[str, Any] | None) -> tuple[str | None, Any]:
    """A table's ``about`` (§5.2): its scope and its project or column, or (None, None)."""
    about = result.get("about") if result is not None else None
    if not isinstance(about, Mapping):
        return None, None
    scope = about.get("scope")
    if scope == "one":
        return "one", about.get("project")
    if scope == "column":
        column = about.get("column")
        return ("column", column) if isinstance(column, str) else (None, None)
    if scope in ("mixed", "none"):
        return scope, None
    return None, None


def _row_names(row: Mapping[str, Any] | None, column: str, project: str) -> bool:
    value = row.get(column) if row is not None else None
    return _known_project(value) and value == project


def _filtered_to(args: Mapping[str, Any], column: str, project: str) -> bool:
    where = args.get("where")
    return isinstance(where, (list, tuple)) and any(
        isinstance(item, Mapping)
        and item.get("field") == column
        and item.get("op") == "="
        and item.get("value") == project
        for item in where
    )


def _counted_for(group: list[_Cite], column: str, project: str) -> bool:
    """The ``count_by`` route: counted by the project column, and every number
    cited from that read is the declared project's own count. The read's
    total, or another project's count, is not about that project."""
    tallies = [cite.fact for cite in group if cite.fact.kind in ("total", "count")]
    return (
        group[0].args.get("count_by") == column
        and len(tallies) > 0
        and all(fact.kind == "count" and fact.key == project for fact in tallies)
    )
