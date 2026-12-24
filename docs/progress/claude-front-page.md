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

Limits: rendered only with software WebGL in Chromium, so speed on real graphics hardware, Safari
and real phones is untested. No screen reader was used.
