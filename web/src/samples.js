// What each demo database is about, and questions that make good first tries.
// Every shop question below has a clear answer in the data (checked with SQL).
export const ABOUT = {
  shop: {
    summary: 'A made-up online shop in India: 200 customers in 8 cities, 40 products in 5 categories, and 1,500 orders placed between January and November 2026. Prices are in rupees (INR).',
    facts: [
      'Customers are Consumer, Corporate or Small Business.',
      'Orders are completed, cancelled (never paid) or refunded. Spending and revenue only count completed orders.',
      'Product categories: Electronics, Books, Home, Clothing, Grocery.',
    ],
    questions: [
      'Which city has the most Corporate customers?',
      'How many orders were cancelled?',
      'Who are the top 5 customers by total spending?',
      'Which product category sold the most units in completed orders?',
      'What was the total revenue from completed orders in October 2026?',
      'Which month had the most orders?',
    ],
  },
}

const words = (s) => s.replace(/_/g, ' ').trim()
const NUMERIC = /int|real|num|dec|float|double/i
const NOT_A_GROUP = /(^|_| )(id|name|email|phone|mobile|address|date|time|dob)$/i
const skip = (c) => NOT_A_GROUP.test(c.name) || /[a-z]Id$/.test(c.name)

/** A few starter questions for a visitor's own upload, guessed from its column names and types. */
export function questionsFor(tables) {
  const out = []
  for (const t of tables || []) {
    const cols = t.columns || []
    const nums = cols.filter((c) => NUMERIC.test(c.type || '') && !skip(c))
    const groups = cols.filter((c) => !NUMERIC.test(c.type || '') && !skip(c))
    if (groups[0] && nums[0]) out.push(`What is the average ${words(nums[0].name)} for each ${words(groups[0].name)}?`)
    if (groups[0]) out.push(`Which ${words(groups[0].name)} appears most often in ${words(t.name)}?`)
    if (nums[0]) out.push(`What is the highest ${words(nums[0].name)} in ${words(t.name)}?`)
    if (groups[1]) out.push(`How many ${words(t.name)} are there for each ${words(groups[1].name)}?`)
    out.push(`How many rows are in ${words(t.name)}?`)
  }
  return [...new Set(out)].slice(0, 5)
}
