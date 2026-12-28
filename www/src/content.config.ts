import { defineCollection, z } from 'astro:content';
import { glob } from 'astro/loaders';

const faq = defineCollection({
  loader: glob({ pattern: '*.md', base: './src/content/faq' }),
  schema: z.object({
    id: z.string(),
    question: z.string(),
    /** Section of the FAQ page the question belongs to. */
    group: z.enum([
      'Basics',
      'Directories and data',
      'Operations',
      'Security',
      'Licensing and cloud',
    ]),
    /** Question order inside its group. */
    order: z.number().int(),
  }),
});

const features = defineCollection({
  loader: glob({ pattern: '*.md', base: './src/content/features' }),
  schema: z.object({
    name: z.string(),
    summary: z.string(),
    icon: z.string(),
    area: z.enum(['Connect', 'Govern', 'Prove', 'Run']),
    screenshot: z.string(),
    screenshotAlt: z.string(),
    caption: z.string(),
    what: z.string(),
    why: z.string(),
    docs: z.array(z.object({ label: z.string(), href: z.string().url() })),
  }),
});

const roadmap = defineCollection({
  loader: glob({ pattern: '*.md', base: './src/content/roadmap' }),
  schema: z.object({
    title: z.string(),
    version: z.string().optional(),
    status: z.enum(['shipped', 'next', 'planned']),
    order: z.number().int(),
  }),
});

const blog = defineCollection({
  loader: glob({ pattern: '*.md', base: './src/content/blog' }),
  schema: z.object({
    title: z.string(),
    description: z.string(),
    pubDate: z.coerce.date(),
    updatedDate: z.coerce.date().optional(),
    tags: z.array(z.string()).default([]),
    draft: z.boolean().default(false),
  }),
});

export const collections = { faq, features, roadmap, blog };
