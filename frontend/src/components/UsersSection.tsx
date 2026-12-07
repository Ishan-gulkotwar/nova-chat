import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { useAuth } from '../auth/AuthContext.tsx'
import { api, type User } from '../lib/api.ts'
import { queryKeys } from '../lib/queryKeys.ts'

/** Admin view of all accounts: promote/demote and activate/deactivate. */
export function UsersSection() {
  const { user: me } = useAuth()
  const queryClient = useQueryClient()
  const users = useQuery({ queryKey: queryKeys.users, queryFn: api.users.list })
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Partial<Pick<User, 'role' | 'is_active'>> }) =>
      api.users.update(id, body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.users }),
  })

  return (
    <section className="space-y-3">
      <div>
        <h3 className="text-lg font-semibold">Users</h3>
        <p className="text-sm text-zinc-400">
          Admins manage providers and users. Everyone's chats are private to them.
        </p>
      </div>
      {update.error && (
        <p role="alert" className="text-sm text-red-400">
          {update.error.message}
        </p>
      )}
      <ul className="divide-y divide-zinc-800 rounded-xl border border-zinc-800">
        {users.data?.map((user) => {
          const isMe = user.id === me?.id
          return (
            <li
              key={user.id}
              aria-label={user.email}
              className="flex flex-wrap items-center gap-3 px-4 py-3 text-sm"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate">
                  {user.email} {isMe && <span className="text-zinc-500">(you)</span>}
                </p>
                {user.name && <p className="text-xs text-zinc-500">{user.name}</p>}
              </div>
              <label className="flex items-center gap-1.5">
                <span className="sr-only">Role for {user.email}</span>
                <select
                  value={user.role}
                  disabled={isMe}
                  onChange={(e) =>
                    update.mutate({ id: user.id, body: { role: e.target.value as User['role'] } })
                  }
                  className="rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1 disabled:opacity-50"
                >
                  <option value="user">User</option>
                  <option value="admin">Admin</option>
                </select>
              </label>
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={user.is_active}
                  disabled={isMe}
                  onChange={(e) => update.mutate({ id: user.id, body: { is_active: e.target.checked } })}
                  className="accent-indigo-500"
                />
                Active
              </label>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
