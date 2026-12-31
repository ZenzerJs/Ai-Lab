import { createContext } from "react";
import type { RunRecord } from "../../types";

// Keep provisional rows out of every historical analysis payload. Only the
// explicitly labeled campaign comparison subscribes to this separate source.
export const ProvisionalCampaignContext = createContext<RunRecord[]>([]);
