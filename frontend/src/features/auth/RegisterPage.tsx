import { type FormEvent, useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import {
  MAX_DISPLAY_NAME_LENGTH,
  MIN_PASSWORD_LENGTH,
  formatAuthApiError,
  sanitizeNextPath,
  sanitizePostAuthRedirect,
  validateDisplayNameInput,
  validateEmailInput,
  validateRegisterPassword,
} from "@/features/auth/validation";
import { useAuthQuery, useRegisterMutation } from "@/shared/api/auth";
import { Button } from "@/shared/ui/Button";

export function RegisterPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const rawNext = searchParams.get("next");
  const redirectTarget = sanitizePostAuthRedirect(rawNext);
  const safeNextForLink = sanitizeNextPath(rawNext);

  const { data: currentUser, isLoading: isAuthLoading } = useAuthQuery();
  const registerMutation = useRegisterMutation();

  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      setPassword("");
    };
  }, []);

  if (!isAuthLoading && currentUser) {
    return <Navigate to={redirectTarget} replace />;
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setValidationError(null);
    registerMutation.reset();

    const nameError = validateDisplayNameInput(displayName);
    if (nameError) {
      setValidationError(nameError);
      return;
    }

    const emailError = validateEmailInput(email);
    if (emailError) {
      setValidationError(emailError);
      return;
    }

    const passwordError = validateRegisterPassword(password);
    if (passwordError) {
      setValidationError(passwordError);
      return;
    }

    try {
      await registerMutation.mutateAsync({
        display_name: displayName.trim(),
        email: email.trim().toLowerCase(),
        password,
      });
      setPassword("");
      navigate(redirectTarget, { replace: true });
    } catch {
      // Handled by registerMutation.error alert banner.
    }
  }

  const errorMessage =
    validationError ??
    (registerMutation.isError ? formatAuthApiError(registerMutation.error) : null);
  const loginHref =
    rawNext && safeNextForLink !== "/"
      ? `/login?next=${encodeURIComponent(safeNextForLink)}`
      : "/login";

  return (
    <section className="mx-auto max-w-md py-6">
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-6 shadow-sm">
        <div className="mb-6 space-y-1">
          <h1 className="text-2xl font-bold tracking-tight text-zinc-50">Create an account</h1>
          <p className="text-sm text-zinc-400">
            Register a TuneFlow listener profile to manage your account.
          </p>
        </div>

        {errorMessage ? (
          <div
            role="alert"
            className="mb-4 rounded-lg border border-red-900/60 bg-red-950/40 px-4 py-3 text-sm text-red-200"
          >
            {errorMessage}
          </div>
        ) : null}

        <form noValidate onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="register-display-name" className="block text-sm font-medium text-zinc-200">
              Display name
            </label>
            <input
              id="register-display-name"
              name="display_name"
              type="text"
              autoComplete="name"
              required
              maxLength={MAX_DISPLAY_NAME_LENGTH}
              disabled={registerMutation.isPending}
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
              placeholder="Mira Listener"
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="register-email" className="block text-sm font-medium text-zinc-200">
              Email address
            </label>
            <input
              id="register-email"
              name="email"
              type="email"
              autoComplete="email"
              required
              disabled={registerMutation.isPending}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="listener@example.com"
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="register-password" className="block text-sm font-medium text-zinc-200">
              Password
            </label>
            <input
              id="register-password"
              name="password"
              type="password"
              autoComplete="new-password"
              required
              disabled={registerMutation.isPending}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
            />
            <p className="text-xs text-zinc-400">
              Use at least {MIN_PASSWORD_LENGTH} characters. Passwords are stored verbatim with spaces preserved.
            </p>
          </div>

          <Button type="submit" disabled={registerMutation.isPending} className="w-full">
            {registerMutation.isPending ? "Creating account..." : "Create account"}
          </Button>
        </form>

        <p className="mt-5 text-center text-sm text-zinc-400">
          Already have an account?{" "}
          <Link
            to={loginHref}
            className="font-medium text-emerald-400 hover:text-emerald-300 focus-visible:outline-none focus-visible:underline"
          >
            Sign in
          </Link>
        </p>
      </div>
    </section>
  );
}
