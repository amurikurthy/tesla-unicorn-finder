# Tesla Unicorn Finder

A private database of used Teslas found in ads. Claude adds the cars, the page ranks them by what you want, and each car's VIN is one button away from your clipboard, so you can check it yourself on a site like [SC01 Check](https://sc01check.com).

It was made for the cars that could have come with **free Supercharging that transfers** (option code SC01): Model S from 2012 and Model X from its first cars, both ordered by January 15, 2017 and delivered by about mid-April 2017. It takes Model 3 and Model Y too.

> Not affiliated with, endorsed by or connected to Tesla or SC01 Check. What's here comes from ads and can be wrong. Check the car's own screen before you buy.

## What it does

- **One table of found cars.** A row for each car: a small drawing in its paint color, VIN, where it was found, price, miles, distance, colors, computers, perks, title, whether it's still for sale, and Claude's recommendation. A `?` means the ad doesn't say. Click a row for everything else, or switch to cards.
- **The VIN, ready to copy.** A misread VIN is flagged, because its check digit doesn't add up. A car whose ad hides the VIN can be saved without one, and you add it later.
- **One row per car.** The same ad is always the same car. Without a VIN, ads are compared by year, trim, colors, miles and place. When it's clear, the ads share a row. When it isn't, both stay and are marked **Same car?**, and you decide.
- **You can fix anything.** The pencil in a row, or a double click, makes every field editable. What you set stays, whatever Claude saves later.
- **Interested or not.** One click in the row, with a reason and a note if you like. Claude can read your answers, and can't change them.
- **Your own notes.** The last column is for notes to yourself, like a call to make. A note isn't an answer: it hides nothing and doesn't change the ranking. Claude can read it, and can't change it.
- **Ranked by what you want.** Claude keeps the list of what you're looking for. Tell Claude, and there's no form to fill in. Green is good, orange is a concern, gray is unknown.
- **What the VIN already says.** Model, year, and for a 2016 or 2017 Model S about when it was built, so you can see which cars are early enough for SC01 before you spend a check on them.

The pictures are drawings, not photos. The real photos are one click away, at the ad.

It looks nothing up. It never calls Tesla, SC01 Check or anything else, and there's no key to add.

## It has to sit behind a login

The app has no login of its own. It believes the `Remote-User`, `Remote-Email` and `Remote-Name` headers from the proxy in front of it, so **nothing but that proxy may reach it**. In the compose file below, the app and Pangolin's container have a network to themselves, and no port is published. Keep it that way: publish no port, and put no other container on that network. Anything on it, or running on the server itself, could pretend to be you.

Until a login is in front of it, every page refuses to open. If you ever switch the login off on the page's address, anyone could pretend to be you.

## Set it up once

You need a server with Docker and a [Pangolin](https://docs.pangolin.net) server.

### 1. The container

1. In Pangolin, add a site of the Pangolin CLI kind. It gives you an ID and a secret.
2. Make a folder called `tesla-unicorn-finder` with a `docker` folder inside it. Copy this into `docker/docker-compose.yml`, then fill in your Pangolin address, the ID and the secret:

```yaml
# tesla-unicorn-finder/docker/docker-compose.yml
name: tesla-unicorn-finder
services:
  # Trusts whatever reaches it, so publish no ports here and put no other containers on this network
  tesla-unicorn-finder:
    image: ghcr.io/amurikurthy/tesla-unicorn-finder:latest
    container_name: tesla-unicorn-finder
    restart: always
    environment:
      - TZ=Etc/UTC
    volumes:
      - ../config:/config                                  # the want list, written by the site
      - ../data:/data                                      # the found cars

  # Pangolin CLI as a site. It reaches the app by name: tesla-unicorn-finder, port 8080
  tesla-unicorn-finder-pangolin-cli:
    image: fosrl/pangolin-cli
    container_name: tesla-unicorn-finder-pangolin-cli
    restart: always
    environment:
      - PANGOLIN_ENDPOINT=https://pangolin.example.com
      - SITE_ID=
      - SITE_SECRET=

networks:
  default:
    name: tesla-unicorn-finder
```

3. Start it from the `docker` folder:

```
docker compose up -d
```

That's the only file you need. The first start makes two folders next to `docker`: `config` for the want list, and `data` for the found cars. You never have to edit anything in them.

### 2. The address

In Pangolin, add one public HTTPS resource such as `vin.example.com`. It serves the page, and Claude's connector at `/mcp`:

- **Target:** the new site, `http`, `tesla-unicorn-finder`, port `8080`
- **Platform SSO on.** A PIN, password or shared link isn't enough, because those don't say who someone is.
- **Rules on**, with one rule: **Bypass Auth**, **Path**, `/mcp`. Use that exact path with no `*`, on Pangolin 1.21.0 or newer. Everything else on the address keeps its login.

The rule is there because Claude can't pass a login page. When it sets up a connector it seems to try the address once without its key. Without the rule, Pangolin answers with its login, and Claude says it couldn't connect. Header authentication on the resource didn't get around that, and Pangolin doesn't check it on a path that bypasses authentication.

Friends need a user on your Pangolin with access to this resource.

### 3. Claude

Make up a username and a **long random password** for Claude. The site's own check of that key is the only thing guarding `/mcp`.

1. On the page, open **Claude** and press **Let Claude in**. Do the next step right away, because the first key to arrive is the one the site keeps.
2. In Claude, add a custom connector with the address `https://vin.example.com/mcp`. Choose **API key**, set **Send as** to **Authorization (no prefix)**, and paste this as the key:

```
Basic <base64 of username:password>
```

For the username `sample` and the password `sample-key`, that's `Basic c2FtcGxlOnNhbXBsZS1rZXk=`. Never put the username and password in the web address, and never paste the key in a chat.

The site remembers the first key it sees (as a hash) and refuses any other. Once Claude is connected, the page says **On since**, with the date. If it says that and Claude still can't connect, another key got there first: press **I changed the key** and connect again right away.

To change the key, press **I changed the key** on the page, then remove the connector in Claude and add it again with a new password. To cut Claude off, press **Turn it off**.

**The key opens `/mcp` and nothing else.** The app refuses any other page asked for with a key, whatever name comes with it. And `/mcp` only goes by the key: being signed in doesn't open it.

## Update

From the `docker` folder:

```
docker compose pull && docker compose up -d
```

That's all. The want list and the cars live in `config` and `data`, and survive. A newer version upgrades the saved data when it starts, and first keeps a copy of the old data beside it. If an upgrade fails, the page says so and the old data is left as it was. The version is at the bottom of every page.

**Coming from version 2.0:** the Preferences page is gone, and the list Claude used becomes the one list for everyone on the site. Dismissed cars are now ones you're not interested in. **From version 1**, Tesla lookups are gone too: saved Tesla app keys are deleted from the config on the first start, the Pangolin rule for Tesla's public key can go, and the connector is at `/mcp` on the page's own address instead of port 8081.

**Starting over:** stop the containers, delete the `config` and `data` folders, and start again. Then press **Let Claude in** on the page. Claude's connector keeps working with the key it has, since the site remembers the first key that arrives. Tell Claude your town and what you're looking for, because the want list starts out empty but for Model S and X with free Supercharging.

## What you're looking for

Tell Claude: your town, years, trims, must-haves, colors, states to leave out, and a price limit if you have one. It keeps the list with `set_want_list`, and every car is measured against it. A rule that isn't there counts against no car, so without a price limit no car is too expensive.

## What Claude can call

| Tool | What it does |
| --- | --- |
| `check_cars` | Before opening ads: up to 100 search results at once, each known, maybe or new. |
| `save_found_cars` | Add or update up to 50 cars. |
| `list_found_cars` | Cars, best match first, with everything you entered, and the want list. |
| `set_want_list` | Replace the want list. |

Everything on the page can be read through `list_found_cars`: your answers with reasons and notes, your own notes (`own_note`), what you corrected and what the ad said, price history, and cars that are gone. It can return one car (`vin`, `id` or `link`), only what you changed since a time (`changed_since`), only answered cars (`answered`, `answer`), or the ads checked longest ago (`to_recheck`).

Fields for `save_found_cars`. Each car needs a `vin`, or the ad's `link` when it shows none. Anything the ad doesn't say should be left out:
`vin`, `id` (a car's number, to update that one), `vin_from`, `year`, `model`, `trim`, `paint`, `interior`, `options`, `autopilot`, `fsd`, `free_supercharging`, `premium_connectivity`, `computer`, `mcu`, `screen_checked` (whether a photo of the software screen was read), `title_status`, `accidents`, `miles`, `price`, `seller`, `location` ("City, ST"), `marketplace`, `seen_on` (a site that only copies the ad), `link`, `status` ("for sale", "sold", "gone" or "couldn't check"), `found`, `seen`, `note`, `call` ("look it up" or "skip it"), `why`, `not_a_match` (true needs a `why`, and puts the car near the bottom).

A car seen again needs only its `id` or `link`, and its `price`. One whose ad is over needs only its `id` or `link`, and its `status`.

To take back something saved by mistake, send that field as `null` with the car's `id`, and it goes back to not stated. What you set by hand stays. The answer lists what went under `cleared`, what's yours under `kept`, and what can't be taken back, with the reason, under `not_cleared`.

Fields for `set_want_list`, all optional: `home`, `states_out`, `models`, `years`, `trims`, `performance_cars`, `free_supercharging`, `fsd_bought`, `premium_connectivity`, `computers`, `price`, `price_top_car`, `top_car_miles`, `top_car_trims`, `paint`, `paint_maybe`, `seats`. It replaces the whole list, except that `home` and `states_out` stay when they're left out.

The page also gives the list as JSON, behind the same login: `GET /api/found`.

## Good to know

- **Build dates are estimates** from the serial number, good to about a month.
- **Records change.** Tesla can remove a perk when a car changes hands, so check a VIN shortly before you buy.

## Sources

Town locations are from [GeoNames](https://www.geonames.org) (CC BY 4.0), with a few townships added. The drawings are our own.
