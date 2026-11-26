import { createContext, useContext } from "react";
import type { Profile } from "./api";
export interface Session {
  user: { id: string; username: string; role: string };
  session_id: string;
}
export interface Household {
  session: Session;
  profiles: Profile[];
  profile: Profile | null;
  selectProfile: (id: string) => void;
  reloadProfiles: () => void;
  notice: (message: string) => void;
}
export const HouseholdContext = createContext<Household | null>(null);
export function useHousehold() {
  const value = useContext(HouseholdContext);
  if (!value) throw new Error("Household context missing");
  return value;
}
