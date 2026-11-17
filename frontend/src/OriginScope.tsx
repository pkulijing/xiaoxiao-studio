import { createContext, type ReactNode, useContext, useState } from "react";
import { type OriginFilter, submissionOrigin } from "./api";

const Context = createContext<{
  origin: OriginFilter;
  setOrigin: (origin: OriginFilter) => void;
} | null>(null);

export function OriginProvider({ children }: { children: ReactNode }) {
  const [origin, setOrigin] = useState<OriginFilter>(submissionOrigin);
  return <Context.Provider value={{ origin, setOrigin }}>{children}</Context.Provider>;
}

export function useOriginScope() {
  const shared = useContext(Context);
  const [origin, setOrigin] = useState<OriginFilter>(submissionOrigin);
  return shared ?? { origin, setOrigin };
}

export function OriginOptions() {
  return (
    <>
      <option value="user">我的</option>
      <option value="development">开发测试</option>
      <option value="all">全部</option>
    </>
  );
}
