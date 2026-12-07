// Supabase Auth. The JWT carries app_metadata.company_id; the API trusts nothing else.
import { createClient, type SupabaseClient } from "@supabase/supabase-js";

const url = import.meta.env.VITE_SUPABASE_URL as string | undefined;
const anon = import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined;
const devToken = import.meta.env.VITE_DEV_TOKEN as string | undefined;
const autoEmail = import.meta.env.VITE_AUTO_EMAIL as string | undefined;
const autoPassword = import.meta.env.VITE_AUTO_PASSWORD as string | undefined;

export const supabase: SupabaseClient | null = url && anon ? createClient(url, anon) : null;

export async function getToken(): Promise<string | null> {
  if (devToken) return devToken;
  if (!supabase) return null;
  const { data } = await supabase.auth.getSession();
  return data.session?.access_token ?? null;
}

export async function signIn(email: string, password: string) {
  if (!supabase) throw new Error("Supabase is not configured");
  const { error } = await supabase.auth.signInWithPassword({ email, password });
  if (error) throw error;
}

export async function signOut() {
  await supabase?.auth.signOut();
}

export const usesDevToken = Boolean(devToken);

// Unattended sign-in. When the build carries an account, the app signs itself in
// instead of showing the sign-in page. Everyone who opens the app is that account.
export const usesAutoSignIn = Boolean(url && anon && autoEmail && autoPassword);

export async function autoSignIn(): Promise<boolean> {
  if (!supabase || !autoEmail || !autoPassword) return false;
  const { data } = await supabase.auth.getSession();
  if (data.session) return true;
  const { error } = await supabase.auth.signInWithPassword({ email: autoEmail, password: autoPassword });
  return !error;
}
