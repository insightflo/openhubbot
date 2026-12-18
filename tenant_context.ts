export const DEFAULT_HUB_ID = "default";

export interface HubTenantContext {
  hubId: string;
  ownerUserId: string | null;
  planTier: "self_host" | "cloud_free" | "cloud_pro";
}

export function resolveHubTenantContext(req?: Request): HubTenantContext {
  void req;
  return {
    hubId: DEFAULT_HUB_ID,
    ownerUserId: null,
    planTier: "self_host",
  };
}
