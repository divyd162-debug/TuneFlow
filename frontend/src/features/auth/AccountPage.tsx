import { type FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  MAX_DISPLAY_NAME_LENGTH,
  formatAuthApiError,
  validateDisplayNameInput,
} from "@/features/auth/validation";
import {
  useAuthQuery,
  useLogoutMutation,
  useUpdateProfileMutation,
  useUserProfileQuery,
} from "@/shared/api/auth";
import { ApiClientError } from "@/shared/api/client";
import { Button } from "@/shared/ui/Button";
import { ErrorState, Skeleton } from "@/shared/ui/States";

export function AccountPage() {
  const navigate = useNavigate();
  const { data: authUser } = useAuthQuery();
  const {
    data: profile,
    isLoading: isProfileLoading,
    isError: isProfileError,
    error: profileError,
    refetch: refetchProfile,
  } = useUserProfileQuery(Boolean(authUser));

  const updateMutation = useUpdateProfileMutation();
  const logoutMutation = useLogoutMutation();

  const activeUser = profile ?? authUser;
  const [displayName, setDisplayName] = useState(activeUser?.display_name ?? "");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState(false);

  useEffect(() => {
    if (activeUser?.display_name !== undefined) {
      setDisplayName(activeUser.display_name);
    }
  }, [activeUser?.display_name]);

  if (isProfileLoading && !activeUser) {
    return (
      <section aria-label="Loading account" className="mx-auto max-w-2xl space-y-4">
        <Skeleton className="h-8 w-40" />
        <Skeleton className="h-52 w-full rounded-xl" />
      </section>
    );
  }

  if (isProfileError && !profile && !(profileError instanceof ApiClientError && profileError.status === 401)) {
    return (
      <section className="mx-auto max-w-2xl">
        <ErrorState
          title="Unable to load account"
          message={formatAuthApiError(profileError)}
          onRetry={() => void refetchProfile()}
        />
      </section>
    );
  }

  if (!activeUser) {
    return null;
  }

  async function handleUpdateProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setValidationError(null);
    setSaveSuccess(false);
    updateMutation.reset();

    const nameError = validateDisplayNameInput(displayName);
    if (nameError) {
      setValidationError(nameError);
      return;
    }

    try {
      await updateMutation.mutateAsync({
        display_name: displayName.trim(),
      });
      setSaveSuccess(true);
    } catch {
      // Handled by updateMutation.error alert banner.
    }
  }

  async function handleLogout() {
    logoutMutation.reset();
    try {
      await logoutMutation.mutateAsync();
      navigate("/", { replace: true });
    } catch {
      // Handled by logoutMutation.error alert banner.
    }
  }

  const errorMessage =
    validationError ??
    (updateMutation.isError
      ? formatAuthApiError(updateMutation.error)
      : logoutMutation.isError
        ? formatAuthApiError(logoutMutation.error)
        : null);

  const isUnchanged = displayName.trim() === activeUser.display_name;

  return (
    <section className="mx-auto max-w-2xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-zinc-800/80 pb-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-zinc-50">Account</h1>
          <p className="text-sm text-zinc-400">
            Manage your TuneFlow profile and active session.
          </p>
        </div>

        <Button
          variant="secondary"
          disabled={logoutMutation.isPending}
          onClick={() => void handleLogout()}
        >
          {logoutMutation.isPending ? "Signing out..." : "Sign out"}
        </Button>
      </div>

      {errorMessage ? (
        <div
          role="alert"
          className="rounded-lg border border-red-900/60 bg-red-950/40 px-4 py-3 text-sm text-red-200"
        >
          {errorMessage}
        </div>
      ) : null}

      {saveSuccess ? (
        <div
          role="status"
          className="rounded-lg border border-emerald-800/60 bg-emerald-950/40 px-4 py-3 text-sm text-emerald-200"
        >
          Profile updated.
        </div>
      ) : null}

      <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-6 space-y-6">
        <dl className="grid gap-4 sm:grid-cols-2">
          <div>
            <dt className="text-xs font-medium uppercase tracking-wider text-zinc-400">Email</dt>
            <dd className="mt-1 text-sm font-medium text-zinc-100">{activeUser.email}</dd>
          </div>
          <div>
            <dt className="text-xs font-medium uppercase tracking-wider text-zinc-400">Role</dt>
            <dd className="mt-1 inline-flex items-center rounded-md bg-zinc-800 px-2 py-0.5 text-xs font-medium capitalize text-emerald-400">
              {activeUser.role}
            </dd>
          </div>
        </dl>

        <form noValidate onSubmit={handleUpdateProfile} className="space-y-4 border-t border-zinc-800/80 pt-5">
          <div className="space-y-1.5">
            <label htmlFor="account-display-name" className="block text-sm font-medium text-zinc-200">
              Display name
            </label>
            <input
              id="account-display-name"
              name="display_name"
              type="text"
              required
              maxLength={MAX_DISPLAY_NAME_LENGTH}
              disabled={updateMutation.isPending}
              value={displayName}
              onChange={(event) => {
                setDisplayName(event.target.value);
                if (saveSuccess) {
                  setSaveSuccess(false);
                }
              }}
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
            />
          </div>

          <div className="flex justify-end">
            <Button
              type="submit"
              disabled={updateMutation.isPending || isUnchanged}
            >
              {updateMutation.isPending ? "Saving..." : "Save changes"}
            </Button>
          </div>
        </form>
      </div>
    </section>
  );
}
