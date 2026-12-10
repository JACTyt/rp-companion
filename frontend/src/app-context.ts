import { createContext, useContext } from "react";
import type { Health, Settings } from "./api";

export interface AppState {
  settings: Settings | null;
  setSettings: (s: Settings) => void;
  health: Health | null;
}

export const AppContext = createContext<AppState>({ settings: null, setSettings: () => {}, health: null });
export const useApp = () => useContext(AppContext);
