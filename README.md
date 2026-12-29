# Tesla Unicorn Finder

A private page for shopping used Teslas by VIN. It asks Tesla's own developer API what a car was built with, and answers the questions ads leave out:

- Does it have **free Supercharging that transfers** (option code SC01)?
- Was **Full Self-Driving bought**, or is it a subscription, or nothing?
- Is **Premium Connectivity** on the record?
- Which **Autopilot computer** does it have?

It was made for the cars that could have come with SC01: Model S from 2012 and Model X from its first cars, both ordered by January 15, 2017 and delivered by about mid-April 2017. It opens Model 3 and Model Y records too.

> Not affiliated with, endorsed by or connected to Tesla. Records can change or be wrong, and Tesla can remove a perk. Check the car's own screen before you buy.

## What it does

- **Look up a VIN.** Perks, trim, drive, build date, paint, interior, wheels, seats, battery health when Tesla publishes it, price when new, an estimated warranty, every option code with its price, recalls, the federal build record, and Tesla's drawings of the car from its codes.
- **Never pays twice.** Every car is saved and shared with everyone on the site. Opening it again is free.
- **Several people, several accounts.** Everyone adds their own Tesla app and picks which of their own accounts pays. Nobody can use or see anyone else's key.
- **Stops before the credit runs out.** Tesla gives each account $10 of credit a month, and a lookup costs $0.10. Each account stops at $9 here.
- **Found cars.** A shared database of cars seen in ads, ranked against your preferences, with distance, price history, a button that opens the ad, and a button to look the car up. What the ad says stays apart from what Tesla says, and a perk the ad missed stands out. Green is good, orange is a concern, gray is unknown.
- **A connector for Claude.** Claude can save cars it finds, read the lists, and look up VINs with your accounts only.

## It has to sit behind a login

The app has no login of its own. It believes the `Remote-User`, `Remote-Email` and `Remote-Name` headers from the proxy in front of it, so **nothing but that proxy may reach it**. In the compose file below, the app and Pangolin's container have a network to themselves, and no port is published. Keep it that way: publish no port, and put no other container on that network. Anything on it, or running on the server itself, could pretend to be you.

Until a login is in front of it, every page refuses to open. If you ever switch the login off on the page's address, anyone could pretend to be you.

## Set it up once

You need a server with Docker, a [Pangolin](https://docs.pangolin.net) server on **1.21.0 or newer**, and your own Tesla developer account.

### 1. Your Tesla app

1. Sign in at [developer.tesla.com](https://developer.tesla.com) with your own Tesla account and create an application.
2. Lookups need the **Vehicle Specs** scope. Tick it if the app's API and Scopes page lists it. Many apps don't have it, and then Tesla refuses the lookup and charges nothing. **Tesla's last answers**, under Accounts, can test a second Tesla call on one VIN. That call needs **Vehicle Information** ticked, and Tesla doesn't say whether it works for a car you don't own.
3. Add a payment method and a billing limit if Tesla asks for them. The $10 monthly credit covers what this site spends.
4. Tesla asks every new app to register once with a web address that hosts a public key. The site does that for you: see [Register with Tesla](#5-register-with-tesla). An app that's already registered somewhere else can skip it.

The rest of the site doesn't need it. Preferences and found cars work with no Tesla account added, and so does Claude's connector. Adding your app under **Accounts** checks for free whether Tesla accepts the key and gives it that scope.

### 2. The container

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
      - ../config:/config                                  # accounts and preferences, written by the site
      - ../data:/data                                      # saved cars, and the key that locks the accounts

  # Pangolin CLI as a site. It reaches the app by name: tesla-unicorn-finder, ports 8080 and 8081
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

That's the only file you need. The first start makes two folders next to `docker`: `config` for accounts and preferences, and `data` for the saved cars. You never have to edit anything in them.

### 3. The page's address

In Pangolin, add a public HTTPS resource such as `vin.example.com`:

- **Target:** the new site, `http`, `tesla-unicorn-finder`, port `8080`
- **Authentication:** Pangolin's own login (platform SSO) **on**. A PIN, password or shared link isn't enough, because those don't say who someone is.
- **Rules:** none, apart from the one in step 5

Friends need a user on your Pangolin with access to this resource. Open the page, go to **Accounts**, and add your Tesla app's client ID and secret there.

### 4. Claude's address

Claude can't pass a login page, so its connector gets an address of its own, such as `vin-mcp.example.com`. That port only answers `/mcp`, so its key can't open the page.

1. In Pangolin, add a second public HTTPS resource with **target** `http`, `tesla-unicorn-finder`, port `8081`. Turn platform SSO off and **header authentication on**, with a username and a long random password. No rules.
2. On the page, under **Accounts**, press **Let Claude use my accounts**.
3. In Claude, add a custom connector with the address `https://vin-mcp.example.com/mcp`. Choose **API key**, set **Send as** to **Authorization (no prefix)**, and paste this as the key:

```
Basic <base64 of username:password>
```

For the username `sample` and the password `sample-key`, that's `Basic c2FtcGxlOnNhbXBsZS1rZXk=`. Never put the username and password in the web address, and never paste the key in a chat.

Pangolin checks the key, and the app checks it again: it remembers the first key it sees (as a hash) and refuses any other. To change it, change the password in Pangolin, press **I changed the key** on the page, then remove the connector in Claude and add it again. To cut Claude off, press **Turn it off**.

Not tested yet: whether Pangolin passes the `Authorization` header on to the app. Its open source middleware leaves that header alone. If the connector says no key arrived, that's why.

### 5. Register with Tesla

Only for a new Tesla app, once the page opens at its own address. Under **Accounts**, open **Register with Tesla** on that account. It gives the exact address and path to copy:

1. At developer.tesla.com, add the page's address as an **Allowed Origin** on the app, such as `https://vin.example.com`.
2. In Pangolin, on the page's resource, turn on **Rules** and add one: **Bypass Auth**, **Path**, `/.well-known/appspecific/com.tesla.3p.public-key.pem`. Use that exact path with no `*`, on Pangolin 1.21.0 or newer. Everything else on the page keeps its login.
3. Press **Register with Tesla**. The site makes the key, checks that it can be read without a login, and asks Tesla to register the app. That's free. Tesla's answer shows on the page.

Leave the rule in place, because Tesla wants the key to stay readable. That path returns the public key and nothing else, and ignores any login headers sent with it. The private half is thrown away as soon as the key is made: it would only sign commands to a car, and this site never sends any.

One address holds one key. If Tesla says a key already belongs to another app, open the page at a second address in Pangolin and register the second app there.

## Update

From the `docker` folder:

```
docker compose pull && docker compose up -d
```

That's all. Settings, accounts and cars live in `config` and `data`, and survive. A newer version upgrades the saved data when it starts, and first keeps a copy of the old data beside it. If an upgrade fails, the page says so and the old data is left as it was. The version is at the bottom of every page.

## Your preferences

Open **Preferences** on the page and fill in what matters to you: your town, models, years, trims, must-haves, price, colors and states to leave out. Anything left empty isn't checked. Everyone has their own list, and found cars are ranked by the list of whoever is looking. Claude uses the list of the person whose accounts it uses.

There's no file to edit. The site keeps accounts and preferences in `config/config.json`, with the keys locked. A `want` list typed into that file for an older version still works, for anyone who hasn't saved their own yet.

## What Claude can call

| Tool | What it does |
| --- | --- |
| `save_found_cars` | Add or update up to 50 cars. Free. |
| `list_found_cars` | Found cars, best match for you first, and your preferences. Free. |
| `look_up_vins` | Up to 20 VINs. Saved ones are free, and nothing is spent unless `use_credit` is true. |
| `list_cars` | Every car looked up so far. Free. |
| `credit_left` | Estimated credit on each of your accounts. Free. |
| `raw_answers` | What Tesla really sent for a car, your last answers with errors, and what the site didn't recognize. Free. |

Fields for `save_found_cars`. Only `vin` is required, and anything the ad doesn't say should be left out:
`vin`, `vin_from`, `year`, `model`, `trim`, `paint`, `interior`, `options`, `autopilot`, `fsd`, `free_supercharging`, `premium_connectivity`, `computer`, `mcu`, `title_status`, `accidents`, `miles`, `price`, `seller`, `location` ("City, ST"), `marketplace`, `link`, `found`, `seen`, `note`, `call` ("look it up" or "skip it"), `why`, `not_a_match` (true needs a `why`, and puts the car at the bottom), `dismissed`.

The page has a JSON API behind the same login: `GET /api/me`, `GET /api/cars`, `GET /api/cars/{vin}`, `GET /api/found`, `GET /api/raw/{vin}`, and `POST /api/lookup` with `{"vin": "...", "account": "..."}`.

## When something looks off

- **Raw answer**, at the bottom of a looked-up car, shows what Tesla sent, with a copy button. It also lists the option codes and fields this site has no meaning for.
- **Tesla's last answers**, under Accounts, keeps the last 100 to you, errors included. Only you see those.

Viewing either is free. Keys, tokens and anything that looks like it's about a person are taken out before saving, and everything stays in your `data` folder. An answer holds the car's full VIN, so take that out before you post one anywhere.

## Good to know

- **Credit is an estimate.** Tesla has no way for an app to read its balance. If the same Tesla app is used elsewhere, type the total from Tesla's page under Accounts.
- **Records change.** Tesla's record can be updated after a sale, so SC04 on an old car can mean SC01 was removed. Only the current code shows.
- **Option codes** the site doesn't know show as the raw code.
- **Drawings** load straight from Tesla in your browser and aren't stored. Tesla no longer draws the rear of the first Model S body or the inside of the older Model X, and may not draw every car.
- **Tesla's terms apply to each person.** Its Fleet API agreement bars sharing your credentials with a third party. Add only your own key, only on a server you trust, and read the agreement yourself.
- **Not here:** CARFAX and AutoCheck reports.

## Sources

Town locations are from [GeoNames](https://www.geonames.org) (CC BY 4.0). Recalls and build records are from [NHTSA](https://www.nhtsa.gov). Option code meanings were checked against the community list at [tesla-api.timdorr.com](https://tesla-api.timdorr.com/vehicle/optioncodes).
