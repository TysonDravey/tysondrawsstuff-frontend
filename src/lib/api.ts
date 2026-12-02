import fs from 'fs';
import path from 'path';

const STRAPI_URL = process.env.NEXT_PUBLIC_STRAPI_URL || 'http://localhost:1339';

// Create a fetch function with timeout for build time
async function fetchWithTimeout(url: string, options: RequestInit = {}, timeout = 10000) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeout);

  try {
    const response = await fetch(url, {
      ...options,
      signal: controller.signal,
      headers: {
        'Authorization': `Bearer ${process.env.STRAPI_API_TOKEN}`,
        'Content-Type': 'application/json',
        ...options.headers,
      },
    });
    clearTimeout(timeoutId);
    return response;
  } catch (error) {
    clearTimeout(timeoutId);
    throw error;
  }
}

// Load products from static JSON file (for runtime when Strapi is not available)
function loadStaticProducts(): Record<string, Product> {
  try {
    // In Node.js environment (server-side)
    if (typeof window === 'undefined') {
      const productsPath = path.join(process.cwd(), 'public', 'products-data.json');
      const productsData = fs.readFileSync(productsPath, 'utf-8');
      return JSON.parse(productsData);
    }
    // In browser environment, this shouldn't be called
    return {};
  } catch (error) {
    console.warn('Failed to load static products data:', error);
    return {};
  }
}

export interface StrapiImage {
  id: number;
  url: string;
  alternativeText?: string;
  width: number;
  height: number;
}

export interface Category {
  id: number;
  documentId: string;
  name: string;
  slug: string;
  description?: string;
  sortOrder: number;
  createdAt: string;
  updatedAt: string;
  publishedAt: string;
}

export interface Show {
  id: number;
  documentId: string;
  title: string;
  slug: string;
  location?: string;
  startDate: string;
  endDate: string;
  logo?: StrapiImage;
  description?: string;
  website?: string;
  createdAt: string;
  updatedAt: string;
  publishedAt: string;
}

export interface Product {
  id: number;
  documentId: string;
  title: string;
  price: number;
  description?: string;
  slug: string;
  featured: boolean;
  sold: boolean;
  hasPoster?: boolean;
  /** An 8×10 print is for sale too (SMALL_PRINT_SIZE; Tyson ships these herself, by Lettermail). */
  hasSmallPrint?: boolean;
  /** How the piece is framed on the home page salon wall; 'auto' (or missing) = picked for it. */
  frame?: string; // 'auto' | 'none' | one of FRAME_NAMES (src/lib/frames.ts)
  images?: StrapiImage[];
  category?: Category;
  currentShow?: Show;
  shows?: Show[];
  showPrice?: number;
  createdAt: string;
  updatedAt: string;
  publishedAt: string;
}

export interface StrapiResponse<T> {
  data: T;
  meta: {
    pagination?: {
      page: number;
      pageSize: number;
      pageCount: number;
      total: number;
    };
  };
}

export interface GlobalSettings {
  posterPrice?: number;
  /** Price of the 8×10 prints, shipping included (products with hasSmallPrint). */
  smallPrintPrice?: number;
}

/** Size of the small prints (hasSmallPrint / smallPrintPrice), as shown on the site and in order emails. */
export const SMALL_PRINT_SIZE = '8 × 10″';

// Load site settings from static JSON file (for runtime when Strapi is not available)
function loadStaticSiteSettings(): GlobalSettings {
  try {
    if (typeof window === 'undefined') {
      const settingsPath = path.join(process.cwd(), 'public', 'site-settings.json');
      const settingsData = fs.readFileSync(settingsPath, 'utf-8');
      return JSON.parse(settingsData);
    }
    return {};
  } catch (error) {
    console.warn('Failed to load static site settings:', error);
    return {};
  }
}

export async function fetchGlobal(): Promise<GlobalSettings> {
  // Try static data first (for production runtime)
  try {
    const staticSettings = loadStaticSiteSettings();
    if (staticSettings.posterPrice !== undefined) {
      return staticSettings;
    }
  } catch {
    console.warn('Failed to load global settings from static data, trying Strapi...');
  }

  // Fall back to Strapi API
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/global`);

    if (!response.ok) {
      console.warn('Failed to fetch global settings, returning defaults');
      return {};
    }

    const result: StrapiResponse<GlobalSettings> = await response.json();
    return {
      posterPrice: result.data.posterPrice,
      smallPrintPrice: result.data.smallPrintPrice,
    };
  } catch {
    console.warn('Strapi not available for global settings, returning defaults');
    return {};
  }
}

export async function fetchProducts(): Promise<Product[]> {
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?populate=*&pagination[limit]=100&sort[0]=createdAt:desc`);

    if (!response.ok) {
      console.warn('Failed to fetch products, returning empty array');
      if (typeof window === 'undefined') {
        throw new Error('Failed to fetch products from Strapi. Build aborted to prevent deploying empty content.');
      }
      return [];
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return result.data;
  } catch (error) {
    console.warn('Strapi not available during build for products, returning empty array', error instanceof Error ? error.message : '');
    if (typeof window === 'undefined') {
      throw new Error('Failed to fetch products from Strapi. Build aborted to prevent deploying empty content.');
    }
    return [];
  }
}

export async function fetchProductsPaginated(page: number = 1, limit: number = 16): Promise<{ products: Product[], pagination: { page: number, pageSize: number, pageCount: number, total: number } }> {
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?populate=*&pagination[page]=${page}&pagination[pageSize]=${limit}&sort[0]=createdAt:desc`);

    if (!response.ok) {
      console.warn('Failed to fetch paginated products, returning empty array');
      if (typeof window === 'undefined') {
        throw new Error('Failed to fetch paginated products from Strapi. Build aborted to prevent deploying empty content.');
      }
      return { products: [], pagination: { page: 1, pageSize: limit, pageCount: 0, total: 0 } };
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return {
      products: result.data,
      pagination: result.meta.pagination || { page: 1, pageSize: limit, pageCount: 0, total: 0 }
    };
  } catch (error) {
    console.warn('Strapi not available during build for paginated products, returning empty array', error instanceof Error ? error.message : '');
    if (typeof window === 'undefined') {
      throw new Error('Failed to fetch paginated products from Strapi. Build aborted to prevent deploying empty content.');
    }
    return { products: [], pagination: { page: 1, pageSize: limit, pageCount: 0, total: 0 } };
  }
}

export async function fetchProductBySlug(slug: string): Promise<Product | null> {
  // Try to load from static data first (for production runtime when Strapi is not available)
  try {
    const staticProducts = loadStaticProducts();
    if (staticProducts[slug]) {
      return staticProducts[slug];
    }
  } catch {
    console.warn(`Failed to load product ${slug} from static data, trying Strapi...`);
  }

  // Fall back to Strapi API (for development or build time)
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?filters[slug][$eq]=${slug}&populate=*`);

    if (!response.ok) {
      console.warn(`Failed to fetch product ${slug}, returning null`);
      if (typeof window === 'undefined') {
        throw new Error(`Failed to fetch product ${slug} from Strapi. Build aborted to prevent deploying empty content.`);
      }
      return null;
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return result.data.length > 0 ? result.data[0] : null;
  } catch (error) {
    console.warn(`Strapi not available during build for product ${slug}, returning null`, error instanceof Error ? error.message : '');
    if (typeof window === 'undefined') {
      throw new Error(`Failed to fetch product ${slug} from Strapi. Build aborted to prevent deploying empty content.`);
    }
    return null;
  }
}

export async function fetchProductSlugs(): Promise<string[]> {
  // Try to load from static data first (for build time when Strapi may not be available)
  try {
    const staticProducts = loadStaticProducts();
    const slugs = Object.keys(staticProducts);
    if (slugs.length > 0) {
      return slugs;
    }
  } catch {
    console.warn('Failed to load product slugs from static data, trying Strapi...');
  }

  // Fall back to Strapi API
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?fields[0]=slug`);

    if (!response.ok) {
      console.warn('Failed to fetch product slugs, returning empty array');
      if (typeof window === 'undefined') {
        throw new Error('Failed to fetch product slugs from Strapi. Build aborted to prevent deploying empty content.');
      }
      return [];
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return result.data.map(product => product.slug);
  } catch (error) {
    console.warn('Strapi not available during build for slugs, returning empty array', error instanceof Error ? error.message : '');
    if (typeof window === 'undefined') {
      throw new Error('Failed to fetch product slugs from Strapi. Build aborted to prevent deploying empty content.');
    }
    return [];
  }
}

export function getStrapiImageUrl(image: StrapiImage, format?: string): string {
  let url = image.url;

  // If requesting a specific format and image has formats
  if (format && url.includes('/uploads/')) {
    // For Strapi images, we can request different formats by modifying the URL
    const urlParts = url.split('.');
    const extension = urlParts.pop();
    const baseName = urlParts.join('.');

    // Try to get the format, fallback to original
    switch (format) {
      case 'large':
        url = `${baseName}_large.${extension}`;
        break;
      case 'medium':
        url = `${baseName}_medium.${extension}`;
        break;
      case 'small':
        url = `${baseName}_small.${extension}`;
        break;
      case 'thumbnail':
        url = `${baseName}_thumbnail.${extension}`;
        break;
      default:
        // Keep original URL
        break;
    }
  }

  // If URL is already absolute (http/https), return as-is
  if (url.startsWith('http')) {
    return url;
  }

  // For relative URLs, return as-is (they should be static files in /public)
  // This function is only called at build time, so static generation will work
  return url;
}

export async function fetchFeaturedProducts(): Promise<Product[]> {
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?populate=*&filters[featured][$eq]=true&sort[0]=createdAt:desc`);

    if (!response.ok) {
      console.warn('Failed to fetch featured products, returning empty array');
      if (typeof window === 'undefined') {
        throw new Error('Failed to fetch featured products from Strapi. Build aborted to prevent deploying empty content.');
      }
      return [];
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return result.data;
  } catch {
    console.warn('Strapi not available during build for featured products, returning empty array');
    if (typeof window === 'undefined') {
      throw new Error('Failed to fetch featured products from Strapi. Build aborted to prevent deploying empty content.');
    }
    return [];
  }
}

export async function fetchProductsByCategory(categorySlug: string): Promise<Product[]> {
  // Try to load from static data first
  try {
    const staticProducts = loadStaticProducts();
    const products = Object.values(staticProducts)
      .filter(product => product.category?.slug === categorySlug)
      .sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());

    if (products.length > 0) {
      return products;
    }
  } catch {
    console.warn(`Failed to load category ${categorySlug} from static data, trying Strapi...`);
  }

  // Fall back to Strapi API
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?populate=*&filters[category][slug][$eq]=${categorySlug}&sort[0]=createdAt:desc`);

    if (!response.ok) {
      console.warn(`Failed to fetch products for category ${categorySlug}, returning empty array`);
      if (typeof window === 'undefined') {
        throw new Error(`Failed to fetch products for category ${categorySlug} from Strapi. Build aborted to prevent deploying empty content.`);
      }
      return [];
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return result.data;
  } catch {
    console.warn(`Strapi not available during build for category ${categorySlug}, returning empty array`);
    if (typeof window === 'undefined') {
      throw new Error(`Failed to fetch products for category ${categorySlug} from Strapi. Build aborted to prevent deploying empty content.`);
    }
    return [];
  }
}

export async function fetchProductsByCategoryPaginated(categorySlug: string, page: number = 1, limit: number = 16): Promise<{ products: Product[], pagination: { page: number, pageSize: number, pageCount: number, total: number } }> {
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?populate=*&filters[category][slug][$eq]=${categorySlug}&pagination[page]=${page}&pagination[pageSize]=${limit}&sort[0]=createdAt:desc`);

    if (!response.ok) {
      console.warn(`Failed to fetch paginated products for category ${categorySlug}, returning empty array`);
      if (typeof window === 'undefined') {
        throw new Error(`Failed to fetch paginated products for category ${categorySlug} from Strapi. Build aborted to prevent deploying empty content.`);
      }
      return { products: [], pagination: { page: 1, pageSize: limit, pageCount: 0, total: 0 } };
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return {
      products: result.data,
      pagination: result.meta.pagination || { page: 1, pageSize: limit, pageCount: 0, total: 0 }
    };
  } catch {
    console.warn(`Strapi not available during build for paginated category ${categorySlug}, returning empty array`);
    if (typeof window === 'undefined') {
      throw new Error(`Failed to fetch paginated products for category ${categorySlug} from Strapi. Build aborted to prevent deploying empty content.`);
    }
    return { products: [], pagination: { page: 1, pageSize: limit, pageCount: 0, total: 0 } };
  }
}

export async function fetchCategories(): Promise<Category[]> {
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/categories?sort=sortOrder:asc`);

    if (!response.ok) {
      console.warn('Failed to fetch categories, returning empty array');
      if (typeof window === 'undefined') {
        throw new Error('Failed to fetch categories from Strapi. Build aborted to prevent deploying empty content.');
      }
      return [];
    }

    const result: StrapiResponse<Category[]> = await response.json();
    return result.data;
  } catch {
    console.warn('Strapi not available during build for categories, returning empty array');
    if (typeof window === 'undefined') {
      throw new Error('Failed to fetch categories from Strapi. Build aborted to prevent deploying empty content.');
    }
    return [];
  }
}

export async function fetchCategoriesWithProducts(): Promise<Category[]> {
  try {
    // Get all categories (already sorted by sortOrder)
    const categories = await fetchCategories();

    // Filter categories that have products, maintaining sort order
    const categoriesWithProducts: Category[] = [];

    for (const category of categories) {
      const products = await fetchProductsByCategory(category.slug);
      if (products.length > 0) {
        categoriesWithProducts.push(category);
      }
    }

    // Categories are already sorted by sortOrder from fetchCategories
    return categoriesWithProducts;
  } catch {
    console.warn('Error fetching categories with products, returning empty array');
    return [];
  }
}

export async function fetchCategoryBySlug(slug: string): Promise<Category | null> {
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/categories?filters[slug][$eq]=${slug}`);

    if (!response.ok) {
      if (typeof window === 'undefined') {
        throw new Error(`Failed to fetch category ${slug} from Strapi. Build aborted to prevent deploying empty content.`);
      }
      throw new Error(`HTTP error! status: ${response.status}`);
    }

    const result: StrapiResponse<Category[]> = await response.json();
    return result.data.length > 0 ? result.data[0] : null;
  } catch {
    console.warn(`Strapi not available during build for category ${slug}, returning null`);
    if (typeof window === 'undefined') {
      throw new Error(`Failed to fetch category ${slug} from Strapi. Build aborted to prevent deploying empty content.`);
    }
    return null;
  }
}

export async function fetchPosterProducts(): Promise<Product[]> {
  // Try to load from static data first
  try {
    const staticProducts = loadStaticProducts();
    const products = Object.values(staticProducts)
      .filter(product => product.hasPoster === true)
      .sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());

    if (products.length > 0) {
      return products;
    }
  } catch {
    console.warn('Failed to load poster products from static data, trying Strapi...');
  }

  // Fall back to Strapi API
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?populate=*&filters[hasPoster][$eq]=true&sort[0]=createdAt:desc`);

    if (!response.ok) {
      console.warn('Failed to fetch poster products, returning empty array');
      if (typeof window === 'undefined') {
        throw new Error('Failed to fetch poster products from Strapi. Build aborted to prevent deploying empty content.');
      }
      return [];
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return result.data;
  } catch {
    console.warn('Strapi not available during build for poster products, returning empty array');
    if (typeof window === 'undefined') {
      throw new Error('Failed to fetch poster products from Strapi. Build aborted to prevent deploying empty content.');
    }
    return [];
  }
}

export async function fetchPosterProductsPaginated(page: number = 1, limit: number = 16): Promise<{ products: Product[], pagination: { page: number, pageSize: number, pageCount: number, total: number } }> {
  // Try to load from static data first
  try {
    const staticProducts = loadStaticProducts();
    const allProducts = Object.values(staticProducts)
      .filter(product => product.hasPoster === true)
      .sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());

    if (allProducts.length > 0) {
      const total = allProducts.length;
      const pageCount = Math.ceil(total / limit);
      const start = (page - 1) * limit;
      const products = allProducts.slice(start, start + limit);

      return {
        products,
        pagination: { page, pageSize: limit, pageCount, total }
      };
    }
  } catch {
    console.warn('Failed to load paginated poster products from static data, trying Strapi...');
  }

  // Fall back to Strapi API
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?populate=*&filters[hasPoster][$eq]=true&pagination[page]=${page}&pagination[pageSize]=${limit}&sort[0]=createdAt:desc`);

    if (!response.ok) {
      console.warn('Failed to fetch paginated poster products, returning empty array');
      if (typeof window === 'undefined') {
        throw new Error('Failed to fetch paginated poster products from Strapi. Build aborted to prevent deploying empty content.');
      }
      return { products: [], pagination: { page: 1, pageSize: limit, pageCount: 0, total: 0 } };
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return {
      products: result.data,
      pagination: result.meta.pagination || { page: 1, pageSize: limit, pageCount: 0, total: 0 }
    };
  } catch {
    console.warn('Strapi not available during build for paginated poster products, returning empty array');
    if (typeof window === 'undefined') {
      throw new Error('Failed to fetch paginated poster products from Strapi. Build aborted to prevent deploying empty content.');
    }
    return { products: [], pagination: { page: 1, pageSize: limit, pageCount: 0, total: 0 } };
  }
}

/** Every product with an 8×10 print (hasSmallPrint), newest first. */
export async function fetchSmallPrintProducts(): Promise<Product[]> {
  try {
    const staticProducts = Object.values(loadStaticProducts());
    if (staticProducts.length > 0) {
      return staticProducts
        .filter(product => product.hasSmallPrint === true)
        .sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());
    }
  } catch {
    console.warn('Failed to load 8×10 products from static data, trying Strapi...');
  }
  const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?populate=*&filters[hasSmallPrint][$eq]=true&pagination[pageSize]=200&sort[0]=createdAt:desc`);
  if (!response.ok) {
    throw new Error('Failed to fetch 8×10 products from Strapi. Build aborted to prevent deploying empty content.');
  }
  const result: StrapiResponse<Product[]> = await response.json();
  return result.data;
}

// Show API functions
export async function fetchShows(): Promise<Show[]> {
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/shows?populate=*&sort=startDate:desc`);

    if (!response.ok) {
      console.warn('Failed to fetch shows, returning empty array');
      if (typeof window === 'undefined') {
        throw new Error('Failed to fetch shows from Strapi. Build aborted to prevent deploying empty content.');
      }
      return [];
    }

    const result: StrapiResponse<Show[]> = await response.json();
    return result.data;
  } catch (error) {
    console.warn('Strapi not available during build for shows, returning empty array', error instanceof Error ? error.message : '');
    if (typeof window === 'undefined') {
      throw new Error('Failed to fetch shows from Strapi. Build aborted to prevent deploying empty content.');
    }
    return [];
  }
}

export async function fetchShowBySlug(slug: string): Promise<Show | null> {
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/shows?filters[slug][$eq]=${slug}&populate=*`);

    if (!response.ok) {
      if (typeof window === 'undefined') {
        throw new Error(`Failed to fetch show ${slug} from Strapi. Build aborted to prevent deploying empty content.`);
      }
      throw new Error(`HTTP error! status: ${response.status}`);
    }

    const result: StrapiResponse<Show[]> = await response.json();
    return result.data.length > 0 ? result.data[0] : null;
  } catch {
    console.warn(`Strapi not available during build for show ${slug}, returning null`);
    if (typeof window === 'undefined') {
      throw new Error(`Failed to fetch show ${slug} from Strapi. Build aborted to prevent deploying empty content.`);
    }
    return null;
  }
}

export async function fetchShowSlugs(): Promise<string[]> {
  try {
    const shows = await fetchShows();
    return shows.map(show => show.slug);
  } catch {
    console.warn('Error fetching show slugs, returning empty array');
    return [];
  }
}

export async function fetchProductsByShow(showSlug: string): Promise<Product[]> {
  // Try to load from static data first
  try {
    const staticProducts = loadStaticProducts();
    const products = Object.values(staticProducts)
      .filter(product => product.currentShow?.slug === showSlug || product.shows?.some(show => show.slug === showSlug))
      .sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());

    if (products.length > 0) {
      return products;
    }
  } catch {
    console.warn(`Failed to load show ${showSlug} from static data, trying Strapi...`);
  }

  // Fall back to Strapi API
  try {
    const response = await fetchWithTimeout(`${STRAPI_URL}/api/products?populate=*&filters[$or][0][currentShow][slug][$eq]=${showSlug}&filters[$or][1][shows][slug][$eq]=${showSlug}&sort[0]=createdAt:desc`);

    if (!response.ok) {
      console.warn(`Failed to fetch products for show ${showSlug}, returning empty array`);
      if (typeof window === 'undefined') {
        throw new Error(`Failed to fetch products for show ${showSlug} from Strapi. Build aborted to prevent deploying empty content.`);
      }
      return [];
    }

    const result: StrapiResponse<Product[]> = await response.json();
    return result.data;
  } catch {
    console.warn(`Strapi not available during build for show ${showSlug}, returning empty array`);
    if (typeof window === 'undefined') {
      throw new Error(`Failed to fetch products for show ${showSlug} from Strapi. Build aborted to prevent deploying empty content.`);
    }
    return [];
  }
}