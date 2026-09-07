import { AppDataSource } from "../data-source";
import { User, type UserRole } from "../entities/User";

// The one predicate behind every path that could remove the last admin access
// (role change, deactivation, deletion). Written once because a guard bolted
// onto the deactivate handler alone leaves the demote and delete paths both
// able to strand the install — the bug that locked this install out once
// already.
export type NextUserState = { role?: UserRole; active?: boolean; deleted?: boolean };

// True when the target is currently an active admin, the next state takes that
// away (inactive, deleted, or a non-admin role), and no other active admin
// exists to let anyone back in.
export async function wouldStrandTheInstall(target: User, nextState: NextUserState): Promise<boolean> {
  if (target.role !== "admin" || !target.active) return false;
  const stillAdmin = !nextState.deleted && (nextState.role ?? target.role) === "admin";
  const stillActive = !nextState.deleted && (nextState.active ?? target.active);
  if (stillAdmin && stillActive) return false;
  const activeAdmins = await AppDataSource.getRepository(User).count({ where: { role: "admin", active: true } });
  return activeAdmins <= 1;
}

export const LAST_ADMIN_REFUSAL =
  "This is the last active admin, so it cannot be demoted, deactivated, or deleted — promote another admin first";
