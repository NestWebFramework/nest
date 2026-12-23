<!-- nest:readme -->
# Forum

Boards, topics and posts with moderation, editing, and replies that arrive live.

**Version 0.11.1** · module · works with Nest `>=0.2,<1` · licence MIT

| | |
|---|---|
| package | `nest-forum` |
| name in a manifest | `forum` |
| category | community |
| reference | https://nest-framework.org/docs/reference/modules/forum |

## Using it

In an application's `module.yml`:

```yaml
modules:
  - name: forum
    route: /forum
```

## Settings

| setting | kind | default |
|---|---|---|
| `public_read` | bool | `True` |
| `edit_minutes` | int | `30` |
| `posts_per_page` | int | `30` |
| `topics_per_page` | int | `30` |
| `posts_per_minute` | int | `5` |
| `pictures` | bool | `False` |
| `avatars` | bool | `True` |
| `avatar_tries` | int | `10` |
| `picture_types` | str | `jpeg,png,webp` |
| `picture_mb` | int | `2` |
| `picture_px` | int | `1280` |
| `pictures_per_post` | int | `2` |
| `pictures_member_mb` | int | `10` |
| `pictures_total_mb` | int | `300` |
| `mail_language` | str | `ro` |
| `mute_hours` | str | `1,24,168` |
| `staff_mark` | bool | `False` |
| `public_names` | str | `known_as` |

What each does: the reference page, or the admin panel's Settings.
<!-- /nest:readme -->
