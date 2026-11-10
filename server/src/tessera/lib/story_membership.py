"""Port of `backend/src/lib/storyMembership.ts`: the one accepted-membership predicate every reader query uses.

CONTEXT.md "Story Assignment": a pending assignment has a `storyId` (it is a proposal attached to the Story it
was proposed for) but is invisible to browse, search and evidence selection. Every reader path that means
"is a member of a Story" means this, so there is one predicate to grep for. `article` is the mapped `Article`
or an alias of it.
"""

from sqlalchemy import ColumnElement

ACCEPTED_ASSIGNMENT = "auto_accepted"
PENDING_ASSIGNMENT = "pending_review"


def accepted_membership(article) -> ColumnElement[bool]:
    return article.storyAssignmentStatus == ACCEPTED_ASSIGNMENT


def accepted_membership_sql(alias: str) -> str:
    """The SQL form, for raw queries. The alias is always a literal in this repo's source, never caller input."""
    return f"{alias}.\"storyAssignmentStatus\" = '{ACCEPTED_ASSIGNMENT}'"
