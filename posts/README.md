# Writing a post

Three commands. `bin/site` finds the repo root itself, so you can run it from
any directory inside the repo. Only `publish` needs you on `main`:

```sh
bin/site new "Why I broke my LVM on purpose" linux rhcsa   # start a draft, opens $EDITOR
bin/site preview                                           # localhost:3000, rebuilds on save
bin/site publish                                           # commit, push, deploy, check it's live
```

- **`new`** writes `drafts/why-i-broke-my-lvm-on-purpose.md` from
  `_template.md` and opens it in `$VISUAL`, `$EDITOR` or `nano`. `drafts/` is
  git-ignored, so nothing you write there reaches the public repo until you
  publish it. (It also means a draft lives only on this machine.)
- **`preview`** starts a local server on `localhost:3000` and rebuilds `dist/`
  whenever you save. Drafts show up, marked `[draft]`. Bad front matter fails
  the rebuild right there in the terminal.
- **`publish`** takes the newest draft (or the one you name), sets its date
  to today and moves it to `posts/YYYY-MM-DD-slug.md`. Then it builds as a
  check, commits `post: <title>`, pushes to `main`, waits for GitHub Actions to
  deploy to GitHub Pages and waits until the site reports the new commit. It
  ends by printing the post's URL, which is `/writing/<slug>/`. It refuses to
  start if tracked files have uncommitted changes, or if `main` can't
  fast-forward to `origin/main`. If the build fails, the draft stays where it
  was.

Other commands:

| command             | does                                                            |
|---------------------|-----------------------------------------------------------------|
| `bin/site deploy`   | wait for the latest `main` push to deploy and check it's live   |
| `bin/site rollback` | revert `HEAD` on `main` and deploy; run it again to undo        |
| `bin/site status`   | local vs pushed vs built vs live, and how many drafts           |

To edit a published post: change the file in `posts/`, commit and push (it
deploys automatically; `bin/site deploy` waits until it's live).

## Front matter

| field     | what                                                                     |
|-----------|--------------------------------------------------------------------------|
| `title`   | required                                                                 |
| `date`    | `YYYY-MM-DD`, required; `publish` sets it to the day you publish         |
| `tags`    | `[linux, rhcsa]`: lowercase words joined by `-`; shown next to the post  |
| `summary` | one line for the feed and link previews; defaults to the first paragraph |

Any other field is a build error, so typos don't go unnoticed.

## The body

Plain Markdown: paragraphs, headings, `-`/`1.` lists, `**bold**`, `*italic*`,
`` `code` ``, links, images, `---` rules, and fenced code for commands and
output:

    ```
    $ systemctl --failed
    0 loaded units listed.
    ```

The post title is the page's only `h1`, so `#` and `##` both make a section
heading. Those headings are the stops for the `h`/`l` keys. `###` and `####`
make smaller subheadings. Every heading gets a linkable id made from its text.

A quote starting with `NOTE:`, `WARNING:` or `TIP:` becomes a boxed callout,
the way a man page sets off NOTES:

    > NOTE: Asides and caveats go here.

Any other `>` quote is an ordinary indented quote. A block that starts with `<`
is passed through as raw HTML. The site's CSP allows no inline scripts or
styles, so keep it to plain markup.
