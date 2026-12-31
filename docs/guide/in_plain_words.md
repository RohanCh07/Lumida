# Lumida in plain words

*For anyone. You don't need to know anything about databases.*

## What is it?
Your business keeps its information in databases: customers, orders, payments, bookings. Lumida is a nightly check-up for that information. Every night it looks through your databases, and every morning it tells you what looks wrong.

It's like a careful colleague who reads through all your lists while you sleep and leaves a short note on your desk.

## Why would I need that?
Bad data makes no noise. Everything keeps working, but the numbers are wrong:

- A form on your website stopped saving postal codes three days ago.
- The nightly copy to your reports stopped halfway, so yesterday's sales look low.
- The same customer signed up twice and gets every email twice.
- An order belongs to a customer that was deleted.

Usually someone finds out weeks later, from a customer or a wrong report. Lumida tells you the next morning.

## How does it know what's wrong?
1. **It gets to know your data.** On the first night it learns how your lists fit together. For example, every order belongs to a customer.
2. **It learns what's normal.** How many orders come in on a Tuesday? How often is a phone number left blank? It needs about a week to learn this well. Until then it makes a careful estimate from the dates already in your data.
3. **It notices what's different.** When something is clearly not normal, it tells you and shows the numbers.
4. **It asks you.** Some things only you know, like which days you're closed. It asks short questions, and most of them are yes or no.

## What about a new list or a brand-new database?
There is no "before" to compare with yet, so Lumida does four other things:

- **It looks for things that are wrong in themselves**, like an order for a customer that doesn't exist.
- **It checks how things are stored.** A date kept as plain text sorts wrongly, and someone can type "tomorrow" into it. Lumida says which column it is and how to store it instead.
- **It reads the dates already there.** If every order has a date, Lumida can count the orders of each past day and see what's usual.
- **It asks you.** Each new list gets up to three short questions and a few suggested rules. You say yes or no.

An empty list can't tell it much. That starts when records arrive.

## What do I have to do?
Each morning:

1. **Read the message** in your chat tool (Slack or Microsoft Teams, for example), or open Lumida in your browser. If it says everything looks right, you're done.
2. **Open a problem.** The box *What this means* explains it and tells you what to do first.
3. **Answer one question: is this a real problem?** If you say it's normal, Lumida won't bring it up again. If you're not sure, send the page to someone who knows the data.

## Is it safe?
- **Lumida can only read.** It uses a login that isn't allowed to change or delete anything.
- **It runs on your own computers.** Nothing is sent to the people who make Lumida.
- **AI is optional.** If you turn it on, it sees the names of your tables and totals. Your records are never sent to it, and nothing it suggests is used until a person says yes.

## What does the health score mean?
Every database gets a score out of 100.

| Score | Meaning |
|---|---|
| 85 to 100 | Healthy |
| 60 to 84 | Needs attention |
| Below 60 | Unhealthy: look at it soon |

## Words you'll see
| Word | What it means |
|---|---|
| **Database** | Where your software keeps its information |
| **Table** | One list inside a database, like a sheet in Excel |
| **Record**, or row | One line in a table, for example one order |
| **Field**, or column | One piece of information every record has, for example the order date |
| **Connection** | Two tables that belong together, like orders and customers |
| **Check** | One look at the whole database, usually at night |
| **Problem** | Something that looks wrong, with the numbers that show why |
| **Incident** | A group of problems that probably have the same cause |
| **Rule** | Something that should always be true, like "an order can't be shipped before it's placed" |

You can find the same list inside Lumida under *What the words mean*.

## Who sets it up?
Someone technical does it once, with the [install guide](../setup/install.md). After that, everything happens in the browser.

Want to know how it works underneath? Read [How Lumida works](how_it_works.md).
