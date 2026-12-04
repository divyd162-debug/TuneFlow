import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "@/app/App";

describe("App shell smoke test", () => {
  it("renders the TuneFlow foundation shell without crashing", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: /welcome to tuneflow/i })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: /primary navigation/i })).toBeInTheDocument();
    expect(screen.getByText(/tuneflow player shell/i)).toBeInTheDocument();
  });
});
