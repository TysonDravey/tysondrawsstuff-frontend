import type { Metadata } from 'next';
import ListingPage from '@/components/ListingPage';
import ProductGrid from '@/components/ProductGrid';
import PrintSizeSwitch from '@/components/PrintSizeSwitch';
import { fetchSmallPrintProducts, fetchCategoriesWithProducts, fetchGlobal } from '@/lib/api';
import { siteUrl } from '@/lib/site';
import { formatPrice } from '@/lib/display';

export const metadata: Metadata = {
  title: '8×10 Prints | Tyson Draws Stuff',
  description: '8×10 prints of original artwork by Kirk Brillon, shipping included within Canada.',
  alternates: { canonical: siteUrl('/posters/8x10') },
};

export default async function SmallPrintsPage() {
  const [products, categories, globalSettings] = await Promise.all([
    fetchSmallPrintProducts(),
    fetchCategoriesWithProducts(),
    fetchGlobal(),
  ]);
  const price = globalSettings.smallPrintPrice;

  return (
    <ListingPage
      categories={categories}
      trail={[['Posters', '/posters/'], ['8×10 prints']]}
      eyebrow="Prints"
      title="8×10 prints"
      intro={<>Small prints of some of the originals{price ? `, ${formatPrice(price)} each` : ''}, sized for a standard 8×10 frame. Free shipping within Canada.</>}
    >
      <PrintSizeSwitch current="small" smallCount={products.length} />
      <ProductGrid products={products} smallPrint posterPrice={price} />
    </ListingPage>
  );
}
