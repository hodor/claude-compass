//! Sorting. The items of every type go through one sort of their places, so
//! the binary holds one copy of the sort, a merge of ever longer runs.

use std::cmp::Ordering;
use std::mem;

/// Sorts `items` by `compare`. Items that are equal stay in order.
pub fn sort_by<T>(items: &mut [T], compare: impl Fn(&T, &T) -> Ordering) {
    let mut ranks = rank(items.len(), &|a, b| compare(&items[a], &items[b]));
    for at in 0..items.len() {
        while ranks[at] != at {
            let to = ranks[at];
            items.swap(at, to);
            ranks.swap(at, to);
        }
    }
}

/// Sorts `items` in their own order.
pub fn sort<T: Ord>(items: &mut [T]) {
    sort_by(items, T::cmp);
}

/// For each of `count` places, the place its item has once sorted.
fn rank(count: usize, compare: &dyn Fn(usize, usize) -> Ordering) -> Vec<usize> {
    let mut places: Vec<usize> = (0..count).collect();
    let mut merged = places.clone();
    let mut run = 1;
    while run < count {
        for start in (0..count).step_by(2 * run) {
            let (middle, end) = (count.min(start + run), count.min(start + 2 * run));
            // Two runs in order already are one.
            let is_one = middle == end || compare(places[middle], places[middle - 1]).is_ge();
            let (mut left, mut right) = (start, middle);
            for place in &mut merged[start..end] {
                let is_right =
                    left == middle || (!is_one && right < end && compare(places[right], places[left]).is_lt());
                let from = if is_right { &mut right } else { &mut left };
                *place = places[*from];
                *from += 1;
            }
        }
        mem::swap(&mut places, &mut merged);
        run *= 2;
    }
    let mut ranks = vec![0; count];
    for (rank, place) in places.into_iter().enumerate() {
        ranks[place] = rank;
    }
    ranks
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn items_are_sorted_and_equal_ones_stay_in_order() {
        for count in [0, 1, 2, 3, 7, 40, 500] {
            // A fixed scatter of keys with many equal ones.
            let items: Vec<(usize, String)> =
                (0..count).map(|at| ((at * 7919 + at / 3) % 11, at.to_string())).collect();
            let (mut sorted, mut expected) = (items.clone(), items);
            sort_by(&mut sorted, |a, b| b.0.cmp(&a.0));
            expected.sort_by(|a, b| b.0.cmp(&a.0));
            assert_eq!(sorted, expected, "{count} items");
            sort(&mut sorted);
            expected.sort();
            assert_eq!(sorted, expected, "{count} items in their own order");
        }
    }
}
