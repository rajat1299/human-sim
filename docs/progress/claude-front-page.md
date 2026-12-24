# The 3D front page of a simulated study

The report of a simulated kitchen study opens as a scroll-driven 3D story in plain English, then a
reference section with the same results. The studio is unchanged behind "Show the technical details".
It appears only when the page can tell the story truthfully (`qualifies` in `studio/src/words.ts`).

- **From the study:** every count and verdict, the room's sizes, each person's body shape (GNM v4,
  Apache 2.0, simplified and smoothed), and the stored joints, door and cup at 20 saved moments.
- **Illustration, and the page says so:** clothes, hair, colours, finger positions, walking steps,
  the window, decorations, where people wait, and the see-through cabinet.
- Body surfaces need `HS_GNM_WEIGHTS` and the GNM source when the page is built. Without them the
  page draws stand-ins and says so.
- The page of the 24 December study was rebuilt from the bundle embedded in its first page, which
  was verified when that was made. The study was not run or verified again.

## The 25 December study (PR 17)

- The page shows that study. In the data the page was worked on with: 25 managed it, 14 not
  sure and 1 can't reach today; 31 with the shelf 10 cm lower; then four changed kitchens tie at 32.
  No change is recommended. That data was a development bundle that skipped verification, so it
  was used for layout only.
- A stored motion keeps 20 frames, for up to 250 motions in a study (`FRAMES_IN_ALL` in
  `reports/simulated.py`). The built page of this study is about 20 MB.
- A study’s records verify only on the machine and Python that made them, because the trial key
  includes the platform (and the code and library versions). Build the page where the study was run.
- In the crowd, whoever can't reach stands in the middle of the front row, then those who manage it
  only with the shown change; the rest are dealt evenly between the people not sure and everyone else.

Limits: rendered only with software WebGL in Chromium, so speed on real graphics hardware, Safari
and real phones is untested. No screen reader was used.
