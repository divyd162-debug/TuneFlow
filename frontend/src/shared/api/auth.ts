import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  ApiClientError,
  apiGet,
  apiPatch,
  apiPost,
  clearCsrfToken,
  fetchCsrfToken,
  setUnauthenticatedHandler,
} from "@/shared/api/client";
import { purgeLibraryCache } from "@/shared/api/library";

export type UserRole = "listener" | "admin";

export type AuthUser = {
  id: string;
  email: string;
  display_name: string;
  role: UserRole;
  created_at: string;
};

export type UserProfile = AuthUser & {
  is_active: boolean;
  updated_at: string;
};

export type LoginInput = {
  email: string;
  password: string;
};

export type RegisterInput = {
  email: string;
  password: string;
  display_name: string;
};

export type UpdateProfileInput = {
  display_name: string;
};

export const authQueryKeys = {
  me: ["auth", "me"] as const,
  profile: ["users", "me"] as const,
} as const;

function isAuthUserPayload(value: unknown): value is AuthUser {
  if (!value || typeof value !== "object") {
    return false;
  }
  const record = value as Record<string, unknown>;
  return (
    typeof record.id === "string" &&
    typeof record.email === "string" &&
    typeof record.display_name === "string"
  );
}

export function clearAuthState(queryClient: QueryClient): void {
  clearCsrfToken();
  queryClient.setQueryData<AuthUser | null>(authQueryKeys.me, null);
  queryClient.removeQueries({ queryKey: authQueryKeys.profile });
  purgeLibraryCache(queryClient);
}

export function registerAuthUnauthenticatedHandler(
  queryClient: QueryClient
): () => void {
  setUnauthenticatedHandler(() => {
    clearAuthState(queryClient);
  });
  return () => {
    setUnauthenticatedHandler(null);
  };
}

export async function fetchCurrentAuthUser(): Promise<AuthUser | null> {
  try {
    const data = await apiGet<unknown>("/auth/me", {
      skipAuthInvalidation: true,
    });
    if (!isAuthUserPayload(data)) {
      return null;
    }
    return data;
  } catch (err) {
    if (err instanceof ApiClientError && err.status === 401) {
      return null;
    }
    throw err;
  }
}

export function useAuthQuery() {
  return useQuery<AuthUser | null>({
    queryKey: authQueryKeys.me,
    queryFn: fetchCurrentAuthUser,
    retry: false,
    staleTime: 60_000,
  });
}

export function useUserProfileQuery(enabled = true) {
  return useQuery<UserProfile, ApiClientError>({
    queryKey: authQueryKeys.profile,
    queryFn: () => apiGet<UserProfile>("/users/me"),
    enabled,
    retry: false,
  });
}

async function completeAuthSessionTransition(
  queryClient: QueryClient,
  user: AuthUser
): Promise<void> {
  clearCsrfToken();
  queryClient.setQueryData<AuthUser | null>(authQueryKeys.me, user);
  purgeLibraryCache(queryClient);
  await queryClient.invalidateQueries({ queryKey: authQueryKeys.profile });
  try {
    await fetchCsrfToken(true);
  } catch {
    // Next unsafe mutation will lazily retry CSRF bootstrap if pre-fetch fails.
  }
}

export function useLoginMutation() {
  const queryClient = useQueryClient();

  return useMutation<AuthUser, ApiClientError, LoginInput>({
    mutationFn: (payload) =>
      apiPost<AuthUser>("/auth/login", payload, {
        skipAuthInvalidation: true,
      }),
    onSuccess: async (user) => {
      await completeAuthSessionTransition(queryClient, user);
    },
  });
}

export function useRegisterMutation() {
  const queryClient = useQueryClient();

  return useMutation<AuthUser, ApiClientError, RegisterInput>({
    mutationFn: (payload) =>
      apiPost<AuthUser>("/auth/register", payload, {
        skipAuthInvalidation: true,
      }),
    onSuccess: async (user) => {
      await completeAuthSessionTransition(queryClient, user);
    },
  });
}

export function useLogoutMutation() {
  const queryClient = useQueryClient();

  return useMutation<void, ApiClientError, void>({
    mutationFn: () => apiPost<void>("/auth/logout", {}),
    onSuccess: () => {
      clearAuthState(queryClient);
    },
  });
}

export function useUpdateProfileMutation() {
  const queryClient = useQueryClient();

  return useMutation<UserProfile, ApiClientError, UpdateProfileInput>({
    mutationFn: (payload) => apiPatch<UserProfile>("/users/me", payload),
    onSuccess: (profile) => {
      queryClient.setQueryData<UserProfile>(authQueryKeys.profile, profile);
      const updatedAuthUser: AuthUser = {
        id: profile.id,
        email: profile.email,
        display_name: profile.display_name,
        role: profile.role,
        created_at: profile.created_at,
      };
      queryClient.setQueryData<AuthUser | null>(authQueryKeys.me, () => updatedAuthUser);
    },
  });
}
