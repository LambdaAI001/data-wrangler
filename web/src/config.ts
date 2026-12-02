/** Build-time configuration (Vite inlines VITE_* variables). Defaults suit local dev. */
export const config = {
  apiUrl: import.meta.env.VITE_API_URL ?? "http://localhost:8000",
  oidcAuthority: import.meta.env.VITE_OIDC_AUTHORITY ?? "http://localhost:8080/realms/bella",
  oidcClientId: import.meta.env.VITE_OIDC_CLIENT_ID ?? "bella-web",
  platformAdminRole: import.meta.env.VITE_PLATFORM_ADMIN_ROLE ?? "bella-admin",
};
