# 46. One look for everybody: the thread, the kitten and flat grounds

Date: 2026-12-29
Status: Accepted; takes effect page by page as spec 05 is built
Supersedes: ADR-0031 (theme by role) and, with it, its closed list of six motions. The four page
archetypes, the four shared UI states and the shared-component rule that ADR-0031 kept still stand.
Amends: ADR-0042 (its "no visual change before spec 05" rule ends with spec 05)
Depends on: ADR-0004 (three roles), ADR-0038 (Student first), spec 05

## Context

ADR-0031 gave each role its own palette, fonts and dark ground, so signing in as three users showed three
products. That made the role model easy to demonstrate, and it cost six palettes to keep correct. The product
is now Student first and meant for ordinary readers, who meet one role and one brand. Spec 05 needs a look
that people recognise from the landing page to their desk, by day and by night.

Several directions were built as prototypes and compared. The chosen one draws news as a red woollen thread,
with a kitten that pulls it straight.

## Decision

**One look for every role, by day and by night.** The reader chooses day or night, or follows the device. The
role changes what a page holds, never its fonts or components. A part of a page has one flat ground colour:
pink where the subject is learning, yellow where it is money.

**Red means something.** It is the thread, what is chosen, or a source. White on the red measures 4.6:1. Red on
the coloured grounds is about 3:1 to 3.8:1, so red text is 24px and bold, or larger. Colour never carries
meaning alone.

**The kitten has fixed jobs** (untangle, pull, carry, jump, dig), and none is drawn for one Story. The words
change, the act does not. The opening film is the exception: it is made by hand and not connected to the news.

**The kitten, its ball and the thread are clay**: soft shapes with light on them, drawn live in the browser. The
grounds, the logo and the rows that carry words stay flat. Left alone, the clay moves twelve times a second, like
a stop-motion film. What follows a finger or the scroll is drawn at every frame.

**A phone comes first.** The page's words and buttons never wait for the clay. A device that can't keep up gets a
less sharp picture, and if that isn't enough the same kitten drawn flat, with the same poses. So does a browser
without WebGL2.

**Where the kitten appears:** the landing page, sign-up, empty pages, loading, and a signed-in person's desk.
There it moves once and then sits still. It is not shown beside search results, in Admin, or with news about
deaths, attacks, war or disasters.

**Reduced motion** shows the last picture of a film and no movement. Every page works without animation.

## Considered options

- **Keep a theme per role.** Six palettes to maintain, and a landing page that looks like none of the desks.
- **A look without a character, or with a different one.** Prototyped in several forms. The kitten's version
  got the best score in review.
- **A flat drawn kitten only.** Built first, and 36 KB lighter. The clay one reads more as a character. The flat
  one stays as the fallback.
- **The claymation kit in the page.** 244 KB with three.js, and 8.7 seconds until the first picture in a new
  browser. It sculpts the head and the ears in advance instead, and the page draws the finished shapes itself.

## Consequences

- `DESIGN.md`, `tokens.css` and the tests that hold them together are rewritten for one token set with a day
  and a night value, instead of six palettes.
- Admin pages take the colours and type, and nothing else changes there.
- The old look stays on pages that have not been rebuilt yet, so `main` shows both for a while. A release
  waits until its pages are done.
- Clay needs its own small renderer, and two ways of drawing the kitten have to stay in step.
- The kitten is a cost: a news product with a mascot can look unserious. The rule about grim news is the
  guard, and it has to hold in code, because no person checks each day's page.
- A tool for programmers, Yarn, has a kitten as its logo. A trademark search is due before a public launch.
