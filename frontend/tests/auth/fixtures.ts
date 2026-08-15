export const AUTHENTICATED = {
  user: {
    id: "42",
    email: "user@example.com",
    display_name: "Pilot User",
    role: "user",
  },
  csrf_token: "A".repeat(43),
  config: {
    max_message_length: 32_768,
  },
} as const;
